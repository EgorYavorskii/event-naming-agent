from __future__ import annotations

import os
import time
from types import SimpleNamespace
from pathlib import Path

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from src import ui
from src.excel_output import build_workbook
from src.mock_llm import MOCK_MODEL_NAME, mock_llm
from src.openrouter_client import OpenRouterError, call_openrouter
from src.parsers import (
    catalog_as_text,
    normalize_feature_filename,
    numbered_requirements_text,
    parse_catalog,
    parse_text_document,
    regulation_excerpt,
)
from src.relevance import assess_document
from src.prompts import SYSTEM_PROMPT, build_generation_prompt, build_questions_prompt, build_risk_revision_prompt
from src.review import CRITERIA, MAX_ATTEMPTS, PASS_SCORE, Review, Stage, generate_reviewed_result
from src.schemas import QUESTIONS_JSON_SCHEMA, QuestionsResponse
from src.validators import validate_inputs
from src.workflow import (
    CHECK_FIELDS,
    answers_payload,
    changed_inputs,
    confirmed_reuse_names,
    decision_items,
    excel_filename,
    filter_questions,
    make_fingerprint,
    merge_decisions,
    missing_inputs,
    model_decisions,
    plural,
    seconds,
    product_label,
    reopened_decision,
    row_status,
    summary_counts,
)


st.set_page_config(page_title="Агент нейминга событий · учебный проект", page_icon="🏷️", layout="wide")

ASSETS_DIR = Path(__file__).parent / "assets"
DEFAULT_REGULATION_TEXT = (ASSETS_DIR / "regulation.md").read_text(encoding="utf-8")
TEMPLATE_BYTES = (ASSETS_DIR / "tracking_plan_template.xlsx").read_bytes()
EMBEDDED_CATALOG = parse_catalog(ASSETS_DIR / "existing_events_catalog.xlsx")
PRODUCT_CODES = sorted(EMBEDDED_CATALOG.dataframe["Product"].dropna().astype(str).str.strip().unique())
EXAMPLE_DOCX = ASSETS_DIR / "examples" / "пример_БТ_кредитная_заявка.docx"
EXAMPLE_BT_TEXT = (
    "Пользователь открывает экран кредитной заявки. После загрузки формы появляется кнопка «Отправить». "
    "Пользователь заполняет форму и нажимает кнопку. При успешном сохранении система показывает подтверждение. "
    "При ошибке система показывает сообщение и оставляет пользователя на форме. Бизнес-требования не уточняют, "
    "нужен ли отдельный учёт повторной отправки после ошибки."
)
QUESTIONS_MAX_TOKENS = 1500
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def secret(name: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(name, os.getenv(name, default)))
    except Exception:
        return os.getenv(name, default)


API_KEY = secret("OPENROUTER_API_KEY")
DEMO = not API_KEY or secret("DEMO_MODE").strip().lower() in {"1", "true", "yes"}
LLM = mock_llm if DEMO else call_openrouter
MODEL = MOCK_MODEL_NAME if DEMO else secret("OPENROUTER_MODEL", "openrouter/free")
REVIEW_MODEL = MOCK_MODEL_NAME if DEMO else (secret("OPENROUTER_REVIEW_MODEL") or MODEL)

ss = st.session_state
ss.setdefault("regulation_text", DEFAULT_REGULATION_TEXT)
ss.setdefault("regulation_editor", ss.regulation_text)
ss.setdefault("answer_drafts", {})
ss.setdefault("decision_drafts", {})
ss.setdefault("version_counter", 0)

TRANSIENT_KEYS = (
    "parsed", "parse_error", "questions", "questions_error", "draft", "draft_failure",
    "draft_error", "revision_failure", "revision_notice",
)


# ---------- обработчики ----------

def restart() -> None:
    regulation = ss.get("regulation_text", DEFAULT_REGULATION_TEXT)
    ss.clear()
    ss.regulation_text = regulation
    ss.regulation_editor = regulation


def apply_regulation() -> None:
    edited = ss.get("regulation_editor", "").strip()
    if not edited:
        ss.regulation_notice = ("error", "Регламент не может быть пустым. Верните встроенную версию или впишите правила.")
        return
    ss.regulation_text = edited
    ss.regulation_notice = ("success", "Регламент обновлён для этого сеанса. Проверьте требования заново на вкладке «Разметка».")


def restore_regulation() -> None:
    ss.regulation_editor = DEFAULT_REGULATION_TEXT
    ss.regulation_text = DEFAULT_REGULATION_TEXT
    ss.regulation_notice = ("success", "Восстановлена встроенная версия регламента.")


def go(step_number: int) -> None:
    ss.step = step_number


def store_input(widget_key: str) -> None:
    """Копирует значение виджета в постоянное хранилище, которое переживает переходы между шагами."""
    target = {"feature": "v_feature", "product": "v_product", "screenshot_note": "v_note"}[widget_key]
    ss[target] = ss.get(widget_key)


def store_upload() -> None:
    file = ss.get("bt_file")
    ss.v_upload = {"name": file.name, "data": file.getvalue()} if file is not None else None


@st.cache_data(show_spinner=False, max_entries=32)
def cached_parse(name: str, data: bytes):
    """Разбор файла кэшируется по содержимому: повторная проверка того же файла мгновенна."""
    return parse_text_document(SimpleNamespace(name=name, getvalue=lambda: data))


@st.cache_data(show_spinner=False, max_entries=64, ttl=3600)
def cached_llm(model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> dict:
    """Одинаковый запрос к модели не отправляется дважды. Ошибки не кэшируются."""
    return LLM(api_key=API_KEY, model=model, system_prompt=system_prompt, user_prompt=user_prompt,
               schema=QUESTIONS_JSON_SCHEMA, max_tokens=max_tokens)


def save_answer(question_id: str) -> None:
    ss.answer_drafts[question_id] = ss.get(f"answer_{question_id}", "")


def pick_option(question_id: str) -> None:
    value = ss.get(f"option_{question_id}")
    if value:
        ss[f"answer_{question_id}"] = value
        ss.answer_drafts[question_id] = value


def save_decision(key: str) -> None:
    ss.decision_drafts[key] = ss.get(key, "")


def use_suggestion(key: str, text: str) -> None:
    ss[key] = text
    ss.decision_drafts[key] = text


def clear_working_state() -> None:
    for key in list(ss.keys()):
        if str(key).startswith(("answer_", "option_", "decision_v")):
            del ss[key]
    ss.answer_drafts = {}
    ss.decision_drafts = {}
    for key in TRANSIENT_KEYS:
        ss.pop(key, None)


def html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# ---------- вывод результатов проверки ----------

def render_attempts(reviews: list[Review]) -> None:
    rows = []
    for index, review in enumerate(reviews, 1):
        if review.passed:
            verdict = "Пройдена"
        elif index < len(reviews):
            verdict = "Ушла на доработку"
        else:
            verdict = "Не пройдена"
        rows.append({
            "Попытка": index,
            "Оценка": f"{review.score} из 100",
            "Критических замечаний": len(review.blockers),
            "Итог": verdict,
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    last = reviews[-1]
    st.markdown("**Баллы последней проверки**")
    st.dataframe(
        pd.DataFrame([
            {"Критерий": label, "Баллы": f"{getattr(last, field)} из {maximum}"}
            for field, label, maximum in CRITERIA
        ]),
        hide_index=True, width="stretch",
    )


def render_remarks(review: Review) -> None:
    if review.blockers:
        st.markdown("**Критические замечания тестировщика**")
        for remark in review.blockers:
            st.markdown(f"- {remark}")
    if review.feedback:
        st.markdown("**Что исправить**")
        for remark in dict.fromkeys(review.feedback):
            st.markdown(f"- {remark}")


def render_quotes(requirement_ids: str, requirements: dict[str, str]) -> None:
    items = [part.strip() for part in requirement_ids.replace(";", ",").split(",") if part.strip()]
    quotes = "".join(ui.quote_html(item, requirements[item]) for item in items if item in requirements)
    if quotes:
        html(quotes)


def lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


# ---------- шапка ----------

html(ui.CSS)

head, side = st.columns([5, 1], vertical_alignment="bottom")
with head:
    st.title("Агент нейминга событий")
    st.markdown(
        "Превращает бизнес-требования в черновик трекинг-плана: имена событий, момент отправки, "
        "параметры и риски для согласования."
    )
    badges = [("Учебный проект", ""), ("Результат — черновик", "")]
    if DEMO:
        badges.append(("Учебный режим: ответы модели имитируются", "demo"))
    html(ui.badges_html(badges))
with side:
    st.button("Начать заново", type="tertiary", icon=":material/restart_alt:", on_click=restart,
              help="Очистить вводные, ответы и черновик. Изменения регламента сохранятся.")

work_tab, regulation_tab, catalog_tab, help_tab = st.tabs(
    ["Разметка", "Регламент", "Каталог событий", "Как это работает"]
)

# ---------- состояние ----------
# Streamlit удаляет значение виджета, когда его нет на экране. Поэтому вводные хранятся
# отдельно от виджетов (ключи v_*), и при возврате на шаг виджеты заполняются из них.

ss.setdefault("v_feature", "")
ss.setdefault("v_product", None)
ss.setdefault("v_upload", None)
ss.setdefault("v_note", "")
ss.setdefault("step", 1)

feature_value = ss.v_feature or ""
product_value = ss.v_product
upload = ss.v_upload
note_value = ss.v_note or ""
fingerprint = make_fingerprint(
    feature_value, product_value, upload["name"] if upload else "", upload["data"] if upload else None,
    ss.regulation_text, note_value,
)

parsed = ss.get("parsed")
check_changes = changed_inputs(parsed["fp"], fingerprint, CHECK_FIELDS) if parsed else []
parsed_fresh = parsed is not None and not check_changes
check_ok = parsed_fresh and parsed["report"].ok
questions: QuestionsResponse | None = ss.get("questions") if check_ok else None
question_list = questions.questions if questions and questions.status == "ok" else []

draft = ss.get("draft")
draft_changes = changed_inputs(draft["fp"], fingerprint) if draft else []
draft_fresh = draft is not None and check_ok and not draft_changes

max_step = 4 if draft_fresh else (3 if check_ok else 1)
step = min(ss.step, max_step)
if step != ss.step:
    ss.step = step

answered = sum(1 for q in question_list if (ss.get(f"answer_{q.id}") or ss.answer_drafts.get(q.id, "")).strip())
done = {1: check_ok, 2: check_ok and step > 2, 3: draft_fresh, 4: False}
states = ["current" if number == step else ("done" if done[number] else "todo") for number in range(1, 5)]
requirements_map = {item.id: item.text for item in parsed["requirements"]} if parsed_fresh else {}


def inputs_summary() -> None:
    html(ui.meta_html(
        f"Фича: {feature_value} · Продукт: {product_label(product_value)} · Файл: {upload['name'] if upload else '—'}"
    ))


# ---------- вкладка «Разметка» ----------

with work_tab:
    html(ui.steps_html([
        ui.StepState(1, "Вводные", states[0]),
        ui.StepState(2, "Уточнения", states[1]),
        ui.StepState(3, "Черновик и проверка", states[2]),
        ui.StepState(4, "Решения и Excel", states[3]),
    ]))

    # Шаг 1
    if step == 1:
        with st.container(border=True, key="card_inputs"):
            html(ui.step_header_html(
                1, "Вводные",
                "Укажите фичу и продукт и загрузите бизнес-требования (БТ) — документ с описанием "
                "действий пользователя и ответов системы. Все три поля обязательны.",
                done=check_ok,
            ))
            if "feature" not in ss:
                ss.feature = feature_value
            if "product" not in ss:
                ss.product = product_value
            left, right = st.columns(2)
            with left:
                st.text_input("Название фичи", key="feature", max_chars=120, on_change=store_input, args=("feature",))
                st.caption("Как фича называется в БТ. Название попадёт в имя Excel-файла.")
                html(ui.example_html("Отправка кредитной заявки"))
            with right:
                st.selectbox(
                    "Продукт", PRODUCT_CODES, index=None, key="product", format_func=product_label,
                    placeholder="Выберите продукт из каталога", on_change=store_input, args=("product",),
                )
                st.caption("Список взят из каталога событий. Код продукта сам попадёт в имена событий, вводить его не нужно.")
                if product_value:
                    html(ui.meta_html(f"Код в именах событий: {product_value}"))

            st.file_uploader(
                "Бизнес-требования (БТ): PDF или DOCX", type=["pdf", "docx"], key="bt_file", on_change=store_upload,
            )
            if upload and ss.get("bt_file") is None:
                html(ui.saved_html(
                    f"Загружен файл «{upload['name']}» ({max(1, len(upload['data']) // 1024)} КБ). "
                    "Чтобы заменить его, выберите другой файл."
                ))
            st.caption(
                "Только требования к интерфейсу банковского продукта, текстовый PDF или DOCX. Пронумерованные "
                "пункты удобнее: агент ссылается на них в вопросах и рисках."
            )
            with st.expander("Нет своего документа? Учебный пример БТ"):
                html(ui.example_html(EXAMPLE_BT_TEXT))
                if EXAMPLE_DOCX.exists():
                    st.download_button(
                        "Скачать пример в DOCX", EXAMPLE_DOCX.read_bytes(), file_name=EXAMPLE_DOCX.name,
                        mime=DOCX_MIME, icon=":material/description:",
                    )
                st.caption("Пример нужен только для знакомства. В поля и результат он не подставляется.")

            if parsed and check_changes:
                message = "Вводные изменились после проверки: " + ", ".join(check_changes) + "."
                if draft:
                    message += f" Черновик версии {draft['version']} относится к прежним вводным и скрыт."
                st.warning(message + " Нажмите «Проверить требования» снова.", icon=":material/sync_problem:")

            parse_error = ss.get("parse_error")
            if parse_error and parse_error["fp"] == fingerprint:
                st.error("Файл не прочитан. " + parse_error["message"], icon=":material/error:")
            if parsed_fresh:
                for error in parsed["report"].blocking_errors:
                    st.error("Проверка не пройдена. " + error, icon=":material/error:")
                if check_ok:
                    st.success(
                        f"Требования проверены: {plural(len(parsed['selected']), 'пункт', 'пункта', 'пунктов')} для разметки.",
                        icon=":material/check_circle:",
                    )

            missing = missing_inputs(feature_value, product_value, upload is not None)
            if missing:
                html(ui.pending_html("Чтобы продолжить, заполните: " + ", ".join(missing) + "."))
            if check_ok:
                check_column, next_column = st.columns(2)
            else:
                check_column = next_column = st.container()
            with check_column:
                check_clicked = st.button(
                    "Проверить заново" if parsed_fresh else "Проверить требования",
                    type="secondary" if check_ok else "primary", width="stretch",
                    icon=":material/fact_check:", key="check_button",
                )
            if check_ok:
                with next_column:
                    st.button("Далее: уточнения →", type="primary", width="stretch", key="next_1",
                              on_click=go, args=(2,))

            if check_clicked and missing:
                st.error("Не хватает данных: " + ", ".join(missing) + ".", icon=":material/error:")
            elif check_clicked:
                clear_working_state()
                timings = {}
                started = time.perf_counter()
                try:
                    document = cached_parse(upload["name"], upload["data"])
                except ValueError as exc:
                    ss.parse_error = {"fp": fingerprint, "message": str(exc)}
                except Exception:
                    ss.parse_error = {
                        "fp": fingerprint,
                        "message": "Файл не удалось прочитать. Сохраните его заново как DOCX или PDF и загрузите ещё раз.",
                    }
                else:
                    timings["read"] = time.perf_counter() - started
                    requirements = document.requirements
                    report = validate_inputs(document.text, ss.regulation_text, EMBEDDED_CATALOG.dataframe)
                    relevance = assess_document(document.text, requirements, product_value)
                    if document.text.strip() and not requirements:
                        report.blocking_errors.append("В тексте не найдено ни одного пункта требований.")
                    report.blocking_errors.extend(relevance.blocking)
                    report.warnings.extend(relevance.warnings)
                    ss.parsed = {
                        "fp": fingerprint, "bt": document, "requirements": requirements, "report": report,
                        "selected": relevance.selected, "skipped": relevance.skipped, "timings": timings,
                    }
                    if report.ok:
                        with st.status("Агент ищет, что нужно уточнить…", expanded=False) as status:
                            started = time.perf_counter()
                            try:
                                raw = cached_llm(
                                    MODEL, SYSTEM_PROMPT,
                                    build_questions_prompt(
                                        feature_value, product_value, numbered_requirements_text(relevance.selected),
                                        regulation_excerpt(ss.regulation_text),
                                        catalog_as_text(EMBEDDED_CATALOG, product=product_value),
                                    ),
                                    QUESTIONS_MAX_TOKENS,
                                )
                                found = QuestionsResponse.model_validate(raw)
                                found.questions = filter_questions(found.questions)
                                ss.questions = found
                                status.update(label="Требования прочитаны", state="complete")
                            except ValidationError:
                                ss.questions_error = "модель вернула вопросы в неверном формате."
                                status.update(label="Вопросы получить не удалось", state="error")
                            except OpenRouterError as exc:
                                ss.questions_error = str(exc)
                                status.update(label="Вопросы получить не удалось", state="error")
                            timings["questions"] = time.perf_counter() - started
                        ss.step = 2
                st.rerun()


    # Шаг 2
    if step == 2:
        with st.container(border=True, key="card_questions"):
            html(ui.step_header_html(
                2, "Уточнения", "Агент спрашивает только о том, что меняет состав или смысл событий.",
                tag="необязательно",
            ))
            inputs_summary()
            selected, skipped = parsed["selected"], parsed["skipped"]
            timings = parsed.get("timings", {})
            timing_text = f" Файл прочитан за {seconds(timings['read'])}" if "read" in timings else ""
            if "questions" in timings:
                timing_text += f", вопросы подготовлены за {seconds(timings['questions'])}."
            st.success(
                f"Документ прочитан: {plural(len(selected), 'пункт', 'пункта', 'пунктов')} для разметки." + timing_text,
                icon=":material/check_circle:",
            )
            with st.expander(f"Пункты, которые получит агент ({len(selected)})"):
                html("".join(ui.quote_html(item.id, item.text, item.section) for item in selected))
            if skipped:
                with st.expander(f"Пропущенные пункты ({len(skipped)}) — без действий пользователя"):
                    html("".join(ui.quote_html(item.id, item.text, item.section) for item in skipped))
            for warning in parsed["bt"].warnings + parsed["report"].warnings:
                st.warning(warning, icon=":material/warning:")
            if parsed["bt"].images:
                if "screenshot_note" not in ss:
                    ss.screenshot_note = note_value
                st.text_area("Что важно на скриншотах (необязательно)", key="screenshot_note", height=90,
                             on_change=store_input, args=("screenshot_note",))
                st.caption("Агент не видит изображения. Опишите словами то, чего нет в тексте БТ.")
                html(ui.example_html("Кнопка «Отправить» становится активной после заполнения всех полей."))

            if ss.get("questions_error"):
                st.warning(
                    "Вопросы получить не удалось: " + ss.questions_error
                    + " Можно перейти к черновику — неясные места агент вынесет в риски.",
                    icon=":material/warning:",
                )
            elif questions is None:
                st.info("Вопросы не запрошены. Вернитесь на шаг 1 и нажмите «Проверить требования».")
            elif questions.status == "blocked":
                st.warning(
                    (questions.blocked_reason or "Агент не нашёл в требованиях действий пользователя.")
                    + " Дополните БТ и проверьте документ снова.",
                    icon=":material/warning:",
                )
            elif not question_list:
                st.success("Уточнений не нужно. Переходите к черновику.", icon=":material/check_circle:")
            else:
                st.markdown(
                    f"**Вопросов: {len(question_list)}, отвечено: {answered}.** Отвечать не обязательно: вопрос "
                    "без ответа агент вынесет в риски, и решение можно будет принять после черновика."
                )
                for index, question in enumerate(question_list, 1):
                    with st.container(border=True, key=f"question_{question.id}"):
                        meta = [f"Вопрос {index} из {len(question_list)}"]
                        if question.requirement_id:
                            meta.append(f"п. {question.requirement_id}")
                        if question.affected:
                            meta.append(f"затрагивает: {question.affected}")
                        html(ui.meta_html(" · ".join(meta)))
                        render_quotes(question.requirement_id, requirements_map)
                        st.markdown(f"**{question.question}**")
                        if question.reason:
                            st.caption("Почему это важно: " + lower_first(question.reason))
                        if question.options:
                            st.pills(
                                "Варианты из требований", question.options, selection_mode="single",
                                key=f"option_{question.id}", on_change=pick_option, args=(question.id,),
                            )
                        answer_key = f"answer_{question.id}"
                        if answer_key not in ss:
                            ss[answer_key] = ss.answer_drafts.get(question.id, "")
                        st.text_area("Ваш ответ", key=answer_key, on_change=save_answer, args=(question.id,), height=80)
                        st.caption("Одно решение: что учитывать и как. Можно выбрать вариант выше и дополнить его.")
                        if (ss.get(answer_key) or "").strip():
                            html(ui.saved_html("Ответ сохранён. Агент учтёт его в черновике."))
                        else:
                            html(ui.pending_html("Без ответа " + lower_first(question.if_skipped or "вопрос попадёт в риски.")))

            back_column, next_column = st.columns(2)
            with back_column:
                st.button("← Назад: вводные", key="back_2", width="stretch", on_click=go, args=(1,),
                          help="Вернуться к вводным. Ответы сохранятся.")
            with next_column:
                st.button("Далее: черновик →", type="primary", width="stretch", key="next_2", on_click=go, args=(3,))

    # Шаг 3
    if step == 3:
        with st.container(border=True, key="card_draft"):
            html(ui.step_header_html(
                3, "Черновик и проверка",
                f"Агент составит разметку, затем тестировщик оценит её. Нужно от {PASS_SCORE} из 100 и ни одного "
                f"критического замечания. Если оценка ниже, агент доработает разметку — всего до {MAX_ATTEMPTS} попыток.",
                done=draft_fresh,
            ))
            inputs_summary()
            if draft and draft_changes:
                st.warning(
                    f"Черновик версии {draft['version']} сформирован для прежних вводных. Изменилось: "
                    + ", ".join(draft_changes) + ". Он скрыт, чтобы результаты не смешались. "
                    "Верните прежние значения или сформируйте черновик заново.",
                    icon=":material/sync_problem:",
                )
            current_answers = {
                q.id: (ss.get(f"answer_{q.id}") or ss.answer_drafts.get(q.id, "") or "").strip() for q in question_list
            }
            if draft_fresh and draft.get("answers") != current_answers:
                st.info(
                    "Ответы на уточнения изменились после формирования черновика. Сформируйте его заново, "
                    "чтобы агент их учёл.", icon=":material/info:",
                )
            generate_clicked = st.button(
                "Сформировать заново" if draft_fresh else "Сформировать черновик",
                type="secondary" if draft_fresh else "primary", width="stretch",
                icon=":material/auto_awesome:", key="generate_button",
            )
            if draft_fresh:
                st.caption("Новый черновик заменит текущий. Введённые решения по рискам будут сброшены.")

            if generate_clicked:
                note = note_value.strip()
                bt_text = numbered_requirements_text(parsed["selected"])
                if note:
                    bt_text += "\n\nОПИСАНИЕ СКРИНШОТОВ ОТ АНАЛИТИКА:\n" + note
                prompt = build_generation_prompt(
                    feature_value, product_value, bt_text, ss.regulation_text,
                    catalog_as_text(EMBEDDED_CATALOG, product=product_value),
                    answers_payload(question_list, current_answers),
                )
                for key in ("draft_failure", "draft_error", "revision_failure", "revision_notice"):
                    ss.pop(key, None)
                with st.status("Формирую черновик…", expanded=True) as status:
                    def on_stage(stage: Stage) -> None:
                        status.update(label=stage.text)
                        status.write(("✓ " if stage.kind == "passed" else "• ") + stage.text)

                    try:
                        result, reviews = generate_reviewed_result(
                            api_key=API_KEY, model=MODEL, review_model=REVIEW_MODEL, prompt=prompt,
                            catalog=EMBEDDED_CATALOG.dataframe, on_stage=on_stage, product=product_value, llm=LLM,
                        )
                    except ValidationError:
                        ss.draft_error = {"fp": fingerprint, "message": (
                            "Модель вернула ответ в неверном формате. Нажмите «Сформировать черновик» ещё раз. "
                            "Если ошибка повторится, укажите другую модель в настройках приложения."
                        )}
                        status.update(label="Черновик не сформирован", state="error")
                    except (OpenRouterError, ValueError) as exc:
                        ss.draft_error = {"fp": fingerprint, "message": str(exc)}
                        status.update(label="Черновик не сформирован", state="error")
                    else:
                        if result is None:
                            ss.draft_failure = {"fp": fingerprint, "reviews": reviews}
                            status.update(label="Черновик не прошёл проверку", state="error")
                        else:
                            ss.version_counter += 1
                            for key in list(ss.keys()):
                                if str(key).startswith("decision_v"):
                                    del ss[key]
                            ss.decision_drafts = {}
                            ss.draft = {
                                "fp": fingerprint, "result": result, "reviews": reviews,
                                "xlsx": build_workbook(result, TEMPLATE_BYTES),
                                "version": ss.version_counter, "origin": "первичный черновик",
                                "prompt": prompt, "applied": [], "answers": current_answers,
                            }
                            status.update(label="Черновик готов", state="complete")
                            ss.step = 4
                st.rerun()

            draft_error = ss.get("draft_error")
            if draft_error and draft_error["fp"] == fingerprint:
                st.error("Черновик не сформирован. " + draft_error["message"], icon=":material/error:")
            failure = ss.get("draft_failure")
            if failure and failure["fp"] == fingerprint:
                last = failure["reviews"][-1]
                text = (
                    f"Черновик не прошёл проверку за {len(failure['reviews'])} попытки. Последняя оценка — "
                    f"{last.score} из 100, нужно от {PASS_SCORE} без критических замечаний. Excel не сформирован."
                )
                if draft_fresh:
                    text += f" Ниже осталась предыдущая проверенная версия {draft['version']}."
                st.error(text, icon=":material/error:")
                render_remarks(last)
                st.markdown(
                    "**Что можно сделать:** ответьте на уточнения или дополните БТ по замечаниям и сформируйте черновик снова."
                )
                with st.expander("Ход проверки"):
                    render_attempts(failure["reviews"])
            if draft_fresh:
                reviews = draft["reviews"]
                attempt_word = "с первой попытки" if len(reviews) == 1 else f"с попытки {len(reviews)}"
                st.success(
                    f"Версия {draft['version']} ({draft['origin']}): проверка тестировщика пройдена {attempt_word}, "
                    f"{reviews[-1].score} из 100.",
                    icon=":material/verified:",
                )
                with st.expander("Ход проверки и баллы"):
                    render_attempts(reviews)

            back_column, next_column = st.columns(2)
            with back_column:
                st.button("← Назад: уточнения", key="back_3", width="stretch", on_click=go, args=(2,),
                          help="Вернуться к уточнениям. Черновик сохранится, пока вводные не изменились.")
            if draft_fresh:
                with next_column:
                    st.button("Далее: решения и Excel →", type="primary", width="stretch", key="next_3",
                              on_click=go, args=(4,))

    # Шаг 4
    if step == 4:
        result = draft["result"]
        version = draft["version"]
        counts = summary_counts(result)
        typed_keys = [f"decision_v{version}_{i}" for i in range(1, len(result.risks) + 1)]

        def decision_text(key: str) -> str:
            return (ss.get(key) or ss.decision_drafts.get(key, "") or "").strip()

        typed_any = any(decision_text(key) for key in typed_keys)
        revision_failure = ss.get("revision_failure")
        if revision_failure and revision_failure["version"] != version:
            revision_failure = None

        with st.container(border=True, key="card_result"):
            html(ui.step_header_html(
                4, "Решения по рискам и Excel",
                "Проверьте события, примите решения по рискам и скачайте файл. Excel остаётся черновиком "
                "до согласования аналитиком.",
            ))
            inputs_summary()
            html(ui.meta_html(
                f"Версия {version} · {draft['origin']} · проверка {draft['reviews'][-1].score} из 100 · "
                f"событий {counts['events']}, готово {counts['ready']}, проверить {counts['to_check']} · "
                f"открытых рисков {counts['risks']}"
            ))

            notice = ss.pop("revision_notice", None)
            if notice:
                st.success(
                    f"Решения применены. Разметка пересобрана и прошла повторную проверку: {notice['score']} из 100. "
                    f"Обновлённый Excel (версия {version}) — кнопка «Скачать» внизу этого шага.",
                    icon=":material/check_circle:",
                )
            if revision_failure:
                if revision_failure.get("message"):
                    reason = revision_failure["message"]
                else:
                    last = revision_failure["reviews"][-1]
                    reason = (
                        f"обновлённая разметка не прошла повторную проверку: {last.score} из 100, нужно от "
                        f"{PASS_SCORE} без критических замечаний."
                    )
                st.warning(
                    "Решения не применены: " + reason + f" Для скачивания осталась предыдущая проверенная версия "
                    f"{version}. Ваши решения сохранены в полях ниже — исправьте их и примените снова.",
                    icon=":material/warning:",
                )
                if revision_failure.get("reviews"):
                    render_remarks(revision_failure["reviews"][-1])

            tab_names = [f"События ({counts['events']})", f"Риски ({counts['risks']})"]
            if draft["applied"]:
                tab_names.append(f"Применённые решения ({len(draft['applied'])})")
            tabs = st.tabs(tab_names)

            with tabs[0]:
                st.caption(
                    "«Готово» — автоматические проверки пройдены. Это ещё не согласование: строки «Проверить» "
                    "посмотрите первыми."
                )
                for number, event in enumerate(result.events, 1):
                    status_label, reason = row_status(event.check)
                    with st.container(border=True, key=f"event_v{version}_{number}"):
                        mark = "✓ Готово" if status_label == "Готово" else "! Проверить"
                        html(ui.meta_html(f"Событие {number} · п. {event.requirement_id} · {mark}"))
                        st.markdown(f"`{event.event_name}`")
                        st.markdown(f"**Когда отправляется событие.** {event.trigger}")
                        st.markdown(
                            "**Параметры события.** "
                            + (f"`{event.dimensions}`" if event.dimensions else "нет")
                        )
                        if reason:
                            st.markdown(f"**Что проверить.** {reason[0].upper() + reason[1:]}.")
                with st.expander("Показать таблицей"):
                    st.dataframe(
                        pd.DataFrame([
                            {
                                "№": n, "Событие": e.event_name, "Пункт БТ": e.requirement_id,
                                "Когда отправляется событие": e.trigger, "Параметры события": e.dimensions,
                                "Статус": " — ".join(filter(None, row_status(e.check))),
                            }
                            for n, e in enumerate(result.events, 1)
                        ]),
                        hide_index=True, width="stretch",
                    )

            with tabs[1]:
                if not result.risks:
                    st.success("Открытых рисков нет. Можно скачивать Excel.", icon=":material/check_circle:")
                else:
                    st.markdown(
                        "Впишите решения, которые уже известны, и нажмите «Применить к разметке». "
                        "Пустые поля останутся открытыми рисками в Excel."
                    )
                    for index, risk in enumerate(result.risks, 1):
                        key = f"decision_v{version}_{index}"
                        with st.container(border=True, key=f"risk_v{version}_{index}"):
                            meta = [f"Риск {index} из {len(result.risks)}", risk.type]
                            if risk.requirement_id:
                                meta.append(f"п. {risk.requirement_id}")
                            meta.append(f"кто решает: {risk.owner}")
                            html(ui.meta_html(" · ".join(meta)))
                            render_quotes(risk.requirement_id, requirements_map)
                            if risk.event_name:
                                st.markdown(f"Событие: `{risk.event_name}`")
                            st.markdown(f"**Нужно решить.** {risk.problem}")
                            previous = reopened_decision(risk, draft["applied"])
                            if previous:
                                st.info(f"Прошлое решение «{previous}» не закрыло риск. Уточните его.", icon=":material/info:")
                            if risk.agent_suggestion:
                                st.markdown(f"**Вариант агента.** {risk.agent_suggestion}")
                                st.button(
                                    "Подставить вариант агента", key=f"suggest_v{version}_{index}", type="tertiary",
                                    icon=":material/content_paste:", on_click=use_suggestion,
                                    args=(key, risk.agent_suggestion),
                                )
                            if key not in ss:
                                ss[key] = ss.decision_drafts.get(key, "")
                            st.text_area("Решение аналитика", key=key, on_change=save_decision, args=(key,), height=90)
                            st.caption("Одно решение: что и когда отправлять. Нет ответа — оставьте поле пустым.")
                            if decision_text(key):
                                html(ui.saved_html("Решение введено. В разметку оно попадёт после «Применить к разметке»."))

                    st.info(
                        "«Применить к разметке» пересоберёт события, связанные с заполненными рисками, и отправит "
                        f"всю разметку тестировщику на повторную проверку — до {MAX_ATTEMPTS} попыток. Если проверка "
                        "пройдёт, появится новая версия Excel. Если нет, останется текущая проверенная версия, "
                        "а ваши решения сохранятся в полях.",
                        icon=":material/info:",
                    )
                    apply_clicked = st.button(
                        "Применить к разметке", type="primary" if typed_any else "secondary",
                        width="stretch", icon=":material/published_with_changes:", key=f"apply_v{version}",
                    )
                    texts = [decision_text(key) for key in typed_keys]
                    if apply_clicked and not any(texts):
                        st.error("Впишите решение хотя бы по одному риску.", icon=":material/error:")
                    elif apply_clicked:
                        submitted = decision_items(result.risks, texts)
                        all_decisions = merge_decisions(draft["applied"], submitted)
                        revision_prompt = build_risk_revision_prompt(
                            draft["prompt"], [e.model_dump() for e in result.events], model_decisions(all_decisions),
                            [r.model_dump() for r in result.risks],
                        )
                        ss.pop("revision_failure", None)
                        with st.status("Применяю решения…", expanded=True) as status:
                            def on_revision_stage(stage: Stage) -> None:
                                status.update(label=stage.text)
                                status.write(("✓ " if stage.kind == "passed" else "• ") + stage.text)

                            try:
                                updated, reviews = generate_reviewed_result(
                                    api_key=API_KEY, model=MODEL, review_model=REVIEW_MODEL, prompt=revision_prompt,
                                    catalog=EMBEDDED_CATALOG.dataframe, on_stage=on_revision_stage,
                                    product=draft["fp"].product, llm=LLM,
                                    confirmed_reuse=confirmed_reuse_names(all_decisions), first_stage="apply",
                                )
                            except ValidationError:
                                ss.revision_failure = {"version": version, "reviews": [], "message": (
                                    "модель вернула ответ в неверном формате. Попробуйте применить решения ещё раз."
                                )}
                                status.update(label="Решения не применены", state="error")
                            except (OpenRouterError, ValueError) as exc:
                                ss.revision_failure = {"version": version, "reviews": [], "message": str(exc)}
                                status.update(label="Решения не применены", state="error")
                            else:
                                if updated is None:
                                    ss.revision_failure = {"version": version, "reviews": reviews, "message": ""}
                                    status.update(label="Повторная проверка не пройдена", state="error")
                                else:
                                    ss.version_counter += 1
                                    for key in typed_keys:
                                        ss.pop(key, None)
                                    ss.decision_drafts = {}
                                    ss.draft = {
                                        **draft, "result": updated, "reviews": reviews,
                                        "xlsx": build_workbook(updated, TEMPLATE_BYTES, all_decisions),
                                        "version": ss.version_counter, "origin": "после решений по рискам",
                                        "applied": all_decisions,
                                    }
                                    ss.revision_notice = {"score": reviews[-1].score}
                                    status.update(label="Решения применены", state="complete")
                        st.rerun()

            if draft["applied"]:
                with tabs[2]:
                    st.caption("Эти решения уже учтены в событиях и записаны на листе «Риски» как применённые.")
                    for item in draft["applied"]:
                        with st.container(border=True):
                            meta = [item.get("risk_type", "")]
                            if item.get("requirement_id"):
                                meta.append(f"п. {item['requirement_id']}")
                            if item.get("event_name"):
                                meta.append(f"событие {item['event_name']}")
                            html(ui.meta_html(" · ".join(filter(None, meta))))
                            st.markdown(f"**Вопрос.** {item['question']}")
                            st.markdown(f"**Решение.** {item['decision']}")

            st.divider()
            if revision_failure:
                download_label = f"Скачать предыдущую проверенную версию ({version})"
                st.caption("В этой версии нет решений, которые не прошли повторную проверку.")
            else:
                download_label = f"Скачать Excel (версия {version})"
            st.download_button(
                download_label, data=draft["xlsx"],
                file_name=excel_filename(draft["fp"].feature, normalize_feature_filename), mime=XLSX_MIME,
                type="secondary" if typed_any else "primary", width="stretch", icon=":material/download:",
                key=f"download_v{version}",
            )
            st.caption(
                "Листы Events и Риски. «OK» в столбце «Проверка» значит, что автоматические проверки пройдены, "
                "а не что разметка согласована."
            )
            st.button("← Назад: черновик и проверка", key="back_4", on_click=go, args=(3,),
                      help="Вернуться к шагу 3. Введённые решения по рискам сохранятся.")

# ---------- вкладка «Регламент» ----------

with regulation_tab:
    edited = ss.regulation_text != DEFAULT_REGULATION_TEXT
    st.markdown("Правила, по которым агент строит имена и описывает события. Используется на всех шагах.")
    if edited:
        html(ui.badges_html([("Используется изменённая версия — только в этом сеансе", "demo")]))
    notice = ss.pop("regulation_notice", None)
    if notice:
        kind, text = notice
        (st.error if kind == "error" else st.success)(text)
    view_tab, edit_tab = st.tabs(["Просмотр", "Редактирование"])
    with view_tab:
        st.markdown(ss.regulation_text)
    with edit_tab:
        st.caption(
            "Текст в формате Markdown. После «Применить» черновик, построенный по прежнему регламенту, будет скрыт, "
            "а требования нужно проверить заново. Изменения действуют только в вашем сеансе."
        )
        with st.form("regulation_form", border=False):
            st.text_area("Текст регламента", key="regulation_editor", height=520)
            apply_column, restore_column = st.columns(2)
            with apply_column:
                st.form_submit_button("Применить", type="primary", width="stretch", on_click=apply_regulation)
            with restore_column:
                st.form_submit_button("Вернуть встроенную версию", width="stretch", on_click=restore_regulation)

# ---------- вкладка «Каталог событий» ----------

with catalog_tab:
    st.markdown(
        "Учебный каталог существующих событий. Агент сверяет с ним имена, номера параметров и ищет возможные дубли."
    )
    catalog_filter = st.selectbox(
        "Показать продукт", ["Все продукты", *PRODUCT_CODES], key="catalog_filter",
        format_func=lambda code: code if code == "Все продукты" else product_label(code),
    )
    frame = EMBEDDED_CATALOG.dataframe
    if catalog_filter != "Все продукты":
        frame = frame[frame["Product"] == catalog_filter]
    st.dataframe(
        frame[["Event name", "Product", "Trigger", "Dimensions"]].rename(columns={
            "Event name": "Имя события", "Product": "Код продукта",
            "Trigger": "Когда отправляется событие", "Dimensions": "Параметры события",
        }),
        hide_index=True, width="stretch",
    )

# ---------- вкладка «Как это работает» ----------

with help_tab:
    st.markdown(f"""
**Путь до Excel**

1. **Вводные.** Название фичи, продукт из каталога и файл бизнес-требований. Приложение проверяет файл без обращения к модели.
2. **Уточнения.** Агент задаёт до трёх вопросов. Отвечать не обязательно: вопрос без ответа станет риском.
3. **Черновик и проверка.** Агент составляет разметку, отдельный тестировщик оценивает её. Нужно от {PASS_SCORE} из 100 без критических замечаний, до {MAX_ATTEMPTS} попыток.
4. **Решения и Excel.** Решения по рискам применяются к событиям и проходят повторную проверку. Затем можно скачать новую версию файла.

**Что значит статус**

- «Готово» и «OK» в Excel — автоматические проверки пройдены. Согласование остаётся за аналитиком.
- «Проверить» и «Требует согласования» — есть открытый вопрос, возможный дубль или нарушение регламента.

**Данные**

- Загружайте только учебные или обезличенные документы.
- Агент ничего не публикует: не создаёт задачи, не отправляет файлы в Jira и системы банка.
- Это учебный проект. Оформление опирается на открытую дизайн-систему Core DS, но приложение не является сервисом банка.
""")
    if DEMO:
        st.info(
            "Сейчас включён учебный режим: ключ OpenRouter не настроен, поэтому ответы агента и тестировщика "
            "имитируются по простым правилам. Порог проверки тот же — 90 из 100. Чтобы подключить модель, "
            "добавьте OPENROUTER_API_KEY в настройки (Secrets).",
            icon=":material/science:",
        )
    else:
        st.caption(f"Модель агента: {MODEL}. Модель тестировщика: {REVIEW_MODEL}.")
