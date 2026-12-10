from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from src.excel_output import build_workbook
from src.openrouter_client import OpenRouterError, call_openrouter
from src.parsers import catalog_as_text, normalize_feature_filename, parse_catalog, parse_text_document
from src.prompts import SYSTEM_PROMPT, build_generation_prompt, build_questions_prompt, build_risk_revision_prompt
from src.review import MAX_ATTEMPTS, PASS_SCORE, generate_reviewed_result
from src.schemas import QUESTIONS_JSON_SCHEMA, QuestionsResponse
from src.validators import validate_inputs


st.set_page_config(page_title="Агент нейминга событий", page_icon="🧭", layout="wide")

ASSETS_DIR = Path(__file__).parent / "assets"
DEFAULT_REGULATION_TEXT = (ASSETS_DIR / "regulation.md").read_text(encoding="utf-8")
TEMPLATE_BYTES = (ASSETS_DIR / "tracking_plan_template.xlsx").read_bytes()
EMBEDDED_CATALOG = parse_catalog(ASSETS_DIR / "existing_events_catalog.xlsx")
PRODUCT_CODES = sorted(EMBEDDED_CATALOG.dataframe["Product"].dropna().str.strip().unique())


def secret(name: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(name, os.getenv(name, default)))
    except Exception:
        return os.getenv(name, default)


def reset_analysis() -> None:
    for key in ("parsed", "questions", "answers", "result", "xlsx", "reviews",
                "draft_context", "risk_decisions", "revision_reviews", "revision_notice"):
        st.session_state.pop(key, None)


def apply_regulation() -> None:
    edited_text = st.session_state.get("regulation_editor", "").strip()
    if not edited_text:
        st.session_state.regulation_notice = ("error", "Регламент не может быть пустым.")
        return
    st.session_state.regulation_text = edited_text
    st.session_state.regulation_notice = ("success", "Изменения регламента применены к текущему запуску.")
    reset_analysis()


def restore_regulation() -> None:
    st.session_state.regulation_editor = DEFAULT_REGULATION_TEXT
    st.session_state.regulation_text = DEFAULT_REGULATION_TEXT
    st.session_state.regulation_notice = ("success", "Восстановлена встроенная версия регламента.")
    reset_analysis()


if "regulation_text" not in st.session_state:
    st.session_state.regulation_text = DEFAULT_REGULATION_TEXT
if "regulation_editor" not in st.session_state:
    st.session_state.regulation_editor = st.session_state.regulation_text


st.title("Агент нейминга продуктовых событий")
st.caption("Загрузите требования к фиче, чтобы получить черновик трекинг-плана в Excel.")
st.warning("Загружайте только учебные или обезличенные документы.")
image_description = ""

model = secret("OPENROUTER_MODEL", "openrouter/free")
with st.sidebar:
    if st.button("Начать заново", use_container_width=True):
        st.session_state.clear()
        st.rerun()

st.subheader("1. Регламент разметки")
with st.expander("Посмотреть или изменить регламент"):
    preview_tab, edit_tab = st.tabs(["Просмотр", "Редактирование"])

    with preview_tab:
        st.markdown(st.session_state.regulation_text)
        st.caption("Это активная версия регламента, которая будет использована при анализе требований.")

    with edit_tab:
        st.caption("Здесь показывается исходный текст в формате Markdown. После сохранения заголовки, списки и выделение будут оформлены во вкладке «Просмотр».")
        with st.form("regulation_form"):
            st.text_area(
                "Исходный текст регламента",
                key="regulation_editor",
                height=520,
                help="Отредактируйте правила и нажмите «Применить изменения». После изменения нужно заново проверить БТ.",
            )
            apply_column, restore_column = st.columns(2)
            with apply_column:
                st.form_submit_button("Применить изменения", type="primary", use_container_width=True, on_click=apply_regulation)
            with restore_column:
                st.form_submit_button("Вернуть встроенную версию", use_container_width=True, on_click=restore_regulation)

        st.caption("Изменения действуют только в текущей пользовательской сессии.")

if "regulation_notice" in st.session_state:
    notice_type, notice_text = st.session_state.pop("regulation_notice")
    if notice_type == "error":
        st.error(notice_text)
    else:
        st.success(notice_text)

st.subheader("2. Данные запуска")
left, right = st.columns(2)
with left:
    feature = st.text_input("Название фичи *", placeholder="Например, оформление кредитной заявки")
with right:
    product = st.selectbox(
        "Код продукта *", PRODUCT_CODES, index=None, placeholder="Выберите продукт",
        key="selected_product", on_change=reset_analysis,
        help="Список кодов загружается из каталога событий.",
    )

bt_file = st.file_uploader("Бизнес-требования *", type=["pdf", "docx"], on_change=reset_analysis)
st.caption("Подойдёт PDF или DOCX с описанием того, что делает пользователь и что происходит в ответ.")

with st.expander("Каталог существующих событий"):
    st.caption("Учебный каталог. Агент сверяет с ним названия и ищет возможные дубли.")
    st.dataframe(
        EMBEDDED_CATALOG.dataframe[["Event name", "Product", "Trigger"]].rename(
            columns={"Event name": "Имя события", "Product": "Код продукта", "Trigger": "Когда срабатывает"}
        ),
        use_container_width=True, hide_index=True,
    )

if st.button("Проверить бизнес-требования", type="primary", use_container_width=True):
    if bt_file is None:
        st.error("Загрузите бизнес-требования в PDF или DOCX.")
    elif not feature.strip():
        st.error("Укажите название фичи.")
    elif product not in PRODUCT_CODES:
        st.error("Выберите код продукта из списка.")
    else:
        try:
            bt = parse_text_document(bt_file)
            active_regulation = st.session_state.regulation_text
            report = validate_inputs(bt.text, active_regulation, EMBEDDED_CATALOG.dataframe)
            reset_analysis()
            st.session_state.parsed = {"bt": bt, "regulation_text": active_regulation, "catalog": EMBEDDED_CATALOG, "report": report}
        except Exception as exc:
            st.error(f"Не удалось прочитать файлы: {exc}")

if "parsed" in st.session_state and product in PRODUCT_CODES:
    parsed = st.session_state.parsed
    report = parsed["report"]
    if report.blocking_errors:
        for error in report.blocking_errors:
            st.error(error)
    else:
        st.success("Документ прочитан.")
    for warning in parsed["bt"].warnings + parsed["catalog"].warnings + report.warnings:
        st.warning(warning)
    if parsed["bt"].images:
        image_description = st.text_area(
            "Что важно на скриншотах (необязательно)",
            placeholder="Например, кнопка «Отправить» становится активной после заполнения формы.",
            key="image_description",
        )

    st.subheader("3. Уточняющие вопросы")
    api_key = secret("OPENROUTER_API_KEY")
    if st.button("Найти, что нужно уточнить", disabled=not report.ok, use_container_width=True):
        if not api_key:
            st.error("Не настроен OPENROUTER_API_KEY. Добавьте ключ в Secrets приложения.")
        else:
            bt_for_model = parsed["bt"].text + ("\n\nОПИСАНИЕ СКРИНШОТОВ ОТ АНАЛИТИКА:\n" + image_description if image_description.strip() else "")
            prompt = build_questions_prompt(feature, product, bt_for_model, parsed["regulation_text"], catalog_as_text(parsed["catalog"]))
            try:
                with st.spinner("Ищу неоднозначности и неполные требования..."):
                    raw = call_openrouter(api_key=api_key, model=model, system_prompt=SYSTEM_PROMPT, user_prompt=prompt, schema=QUESTIONS_JSON_SCHEMA)
                    st.session_state.questions = QuestionsResponse.model_validate(raw)
            except (OpenRouterError, ValidationError) as exc:
                st.error(str(exc))

if "questions" in st.session_state and product in PRODUCT_CODES:
    questions = st.session_state.questions
    if questions.status == "blocked":
        st.warning(questions.blocked_reason or "В требованиях есть критическая неопределённость. Можно уточнить её ниже или сразу вынести в риски.")
    if not questions.questions:
        st.info("Обязательных уточнений не найдено.")
    else:
        st.info("Можно ответить на вопросы ниже или сразу сформировать черновик. Пропущенные ответы попадут в раздел «Риски».")
        with st.form("answers_form"):
            answers = {}
            for question in questions.questions[:3]:
                st.markdown(f"**{question.requirement_id or 'Общий вопрос'} — {question.question}**")
                if question.reason:
                    st.caption(question.reason)
                if question.options:
                    st.caption("Возможные варианты: " + " · ".join(question.options))
                answers[question.id] = st.text_input(
                    "Ваш ответ",
                    placeholder="Напишите решение или оставьте поле пустым",
                    key=f"answer_{question.id}",
                )
            if st.form_submit_button("Сохранить ответы", use_container_width=True):
                st.session_state.answers = {
                    key: (value.strip() or "Не знаю — вынести в риски")
                    for key, value in answers.items()
                }
                st.success("Ответы сохранены. Теперь можно сформировать черновик.")

if product in PRODUCT_CODES and "parsed" in st.session_state and st.session_state.parsed["report"].ok:
    st.subheader("4. Черновик разметки")
    st.caption(f"Excel доступен после проверки тестировщиком. Проходной балл — {PASS_SCORE} из 100.")
    if st.button("Сформировать черновик", type="primary", use_container_width=True):
        for key in ("result", "xlsx", "reviews", "draft_context", "risk_decisions", "revision_reviews"):
            st.session_state.pop(key, None)
        api_key = secret("OPENROUTER_API_KEY")
        if not api_key:
            st.error("Не настроен OPENROUTER_API_KEY.")
        else:
            parsed = st.session_state.parsed
            answers_text = json.dumps(st.session_state.get("answers", {}), ensure_ascii=False, indent=2)
            image_description = st.session_state.get("image_description", "")
            bt_for_model = parsed["bt"].text + ("\n\nОПИСАНИЕ СКРИНШОТОВ ОТ АНАЛИТИКА:\n" + image_description if image_description.strip() else "")
            prompt = build_generation_prompt(feature, product, bt_for_model, parsed["regulation_text"], catalog_as_text(parsed["catalog"]), answers_text)
            stage = st.empty()
            try:
                result, reviews = generate_reviewed_result(
                    api_key=api_key, model=model,
                    review_model=secret("OPENROUTER_REVIEW_MODEL") or model,
                    prompt=prompt, catalog=parsed["catalog"].dataframe,
                    on_stage=stage.info, product=product,
                )
                st.session_state.reviews = reviews
                if result is not None:
                    for risk in result.risks:
                        risk.analyst_decision = ""
                    st.session_state.xlsx = build_workbook(result, TEMPLATE_BYTES)
                    st.session_state.result = result
                    st.session_state.draft_context = {
                        "prompt": prompt, "catalog": parsed["catalog"].dataframe, "product": product,
                    }
                    st.session_state.draft_generation = st.session_state.get("draft_generation", 0) + 1
            except ValidationError:
                st.error("Модель вернула ответ в неверном формате. Попробуйте сформировать черновик ещё раз.")
            except (OpenRouterError, ValueError) as exc:
                st.error(str(exc))
            finally:
                stage.empty()

if "reviews" in st.session_state:
    reviews = st.session_state.reviews
    last_review = reviews[-1]
    if "result" in st.session_state:
        st.success(f"Проверка пройдена. Тестировщик поставил {last_review.score} из 100.")
    elif not last_review.passed:
        st.warning(f"За {MAX_ATTEMPTS} попытки разметка не прошла проверку. Последняя оценка тестировщика — {last_review.score} из 100.")
    if "result" not in st.session_state and not last_review.passed:
        with st.expander("Что осталось исправить", expanded=True):
            for remark in dict.fromkeys(last_review.blockers + last_review.feedback):
                st.text(remark)

if "result" in st.session_state:
    result = st.session_state.result
    st.subheader("Предпросмотр")
    if st.session_state.pop("revision_notice", False):
        st.success("Разметка пересобрана и прошла повторную проверку. Можно скачать обновлённый Excel.")
    event_rows = [
        {"Имя события": e.event_name, "Когда срабатывает": e.trigger, "Параметры": e.dimensions,
         "Статус": "Проверка пройдена" if e.check == "OK" else "Нужно уточнить"}
        for e in result.events
    ]
    first, second = st.tabs([f"События ({len(event_rows)})", f"Риски ({len(result.risks)})"])
    with first:
        st.dataframe(pd.DataFrame(event_rows), use_container_width=True, hide_index=True)
    with second:
        if not result.risks:
            st.info("Рисков для ручного уточнения нет.")
        else:
            st.caption("Заполните известные решения и нажмите «Применить к разметке». Остальные вопросы останутся открытыми.")
            generation = st.session_state.get("draft_generation", 0)
            with st.form("risk_decisions_form"):
                decisions = []
                for index, risk in enumerate(result.risks, 1):
                    st.text(f"{index}. {risk.problem}")
                    if risk.requirement_id:
                        st.caption(f"Пункт требований — {risk.requirement_id}")
                    if risk.agent_suggestion:
                        st.caption(f"Предложение агента — {risk.agent_suggestion}")
                    decisions.append(st.text_area(
                        f"Решение по риску {index}",
                        value=risk.analyst_decision,
                        placeholder="Например, отправлять событие после успешного сохранения формы.",
                        key=f"risk_decision_{generation}_{index}",
                    ))
                apply_decisions = st.form_submit_button("Применить к разметке")
            if apply_decisions:
                submitted = [
                    {"requirement_id": risk.requirement_id, "question": risk.problem, "decision": decision.strip()}
                    for risk, decision in zip(result.risks, decisions, strict=True) if decision.strip()
                ]
                context = st.session_state.get("draft_context")
                if not submitted:
                    st.info("Укажите хотя бы одно решение.")
                elif not context:
                    st.warning("Сформируйте черновик заново, чтобы применить решения.")
                else:
                    st.session_state.pop("revision_reviews", None)
                    combined = {
                        (item["requirement_id"], item["question"]): item
                        for item in st.session_state.get("risk_decisions", []) + submitted
                    }
                    all_decisions = list(combined.values())
                    revision_prompt = build_risk_revision_prompt(
                        context["prompt"], [event.model_dump() for event in result.events], all_decisions,
                    )
                    stage = st.empty()
                    try:
                        updated, reviews = generate_reviewed_result(
                            api_key=secret("OPENROUTER_API_KEY"), model=model,
                            review_model=secret("OPENROUTER_REVIEW_MODEL") or model,
                            prompt=revision_prompt, catalog=context["catalog"],
                            on_stage=stage.info, product=context["product"],
                        )
                        if updated is None:
                            st.session_state.revision_reviews = reviews
                        else:
                            for risk in updated.risks:
                                risk.analyst_decision = ""
                            st.session_state.xlsx = build_workbook(updated, TEMPLATE_BYTES)
                            st.session_state.result = updated
                            st.session_state.reviews = reviews
                            st.session_state.risk_decisions = all_decisions
                            st.session_state.draft_generation = generation + 1
                            st.session_state.revision_notice = True
                            st.rerun()
                    except ValidationError:
                        st.error("Модель вернула ответ в неверном формате. Попробуйте применить решения ещё раз.")
                    except (OpenRouterError, ValueError) as exc:
                        st.error(str(exc))
                    finally:
                        stage.empty()
            if "revision_reviews" in st.session_state:
                review = st.session_state.revision_reviews[-1]
                st.warning(f"Обновление не прошло проверку ({review.score} из 100). Для скачивания доступна предыдущая версия.")
                for remark in dict.fromkeys(review.blockers + review.feedback):
                    st.text(remark)
    filename = f"разметка_{normalize_feature_filename(feature)}_черновик.xlsx"
    st.download_button("Скачать XLSX", data=st.session_state.xlsx, file_name=filename, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)
    st.caption("Трекинг-план остаётся черновиком до согласования аналитиком.")

