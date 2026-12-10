"""Прогон app.py на имитации Streamlit: сценарии пользователя, проверки и HTML для скриншотов.

Нужен там, где Streamlit не установлен. Запуск из корня проекта:
    python tools/ui_walkthrough/driver.py
    python tools/ui_walkthrough/shots.py   # скриншоты 1280 и 390 px, нужен playwright
HTML и скриншоты — приближение к вёрстке Streamlit, а не настоящий рендер.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_DIR = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parents[1]
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
sys.path.insert(0, str(HERE / "fakest"))
sys.path.insert(0, str(APP_DIR))

import streamlit as st  # noqa: E402  (имитация)
from openpyxl import load_workbook  # noqa: E402

APP_CODE = compile((APP_DIR / "app.py").read_text(), str(APP_DIR / "app.py"), "exec")

BASE_CSS = """
<style>
html,body{margin:0;background:#F3F4F6;color:#0B1F35;font-family:"Source Sans Pro","Source Sans 3",-apple-system,"Segoe UI",Roboto,Arial,sans-serif;font-size:16px}
[data-testid=stMainBlockContainer]{margin:0 auto;padding:6rem 1rem 10rem;max-width:736px}
.vblock{display:flex;flex-direction:column;gap:1rem}
.bordered{border:1px solid #D6DBE1;border-radius:10px;padding:1rem}
.cols{display:flex;gap:1rem;flex-wrap:nowrap}
.cols.va-bottom{align-items:flex-end}
[data-testid=stColumn]{min-width:0;display:flex;flex-direction:column;gap:1rem}
@media (max-width:640px){.cols{flex-wrap:wrap}[data-testid=stColumn]{flex:1 1 100%!important;min-width:100%}}
h1{font-weight:700;margin:0 0 .5rem}
p{margin:0 0 .5rem}
code{background:#EEF0F3;border-radius:4px;padding:.1rem .3rem;font-size:.9em;color:#0B1F35}
.cap,[data-testid=stCaptionContainer]{color:#5C6878;font-size:.875rem}
.wlabel{display:block;font-size:.875rem;margin-bottom:.25rem}
[data-baseweb=input] input,[data-baseweb=textarea] textarea,.sel{box-sizing:border-box;width:100%;background:#EEF0F3;border:1px solid #D6DBE1;border-radius:10px;padding:.5rem .75rem;font:inherit;color:#0B1F35}
[data-baseweb=input],[data-baseweb=textarea],[data-baseweb=select]>div{border:1px solid transparent;border-radius:10px}
.sel{display:flex;justify-content:space-between}.sel.ph{color:#5C6878}
.drop{display:flex;justify-content:space-between;align-items:center;gap:1rem;background:#EEF0F3;border:1px solid #D6DBE1;border-radius:10px;padding:1rem}
.file{margin-top:.5rem;font-size:.9rem}
.btn{font:inherit;border-radius:10px;padding:.45rem .9rem;cursor:pointer;min-height:2.5rem}
.btn.primary{background:#D92B1F;color:#fff;border:1px solid #D92B1F}
.btn.secondary{background:#fff;color:#0B1F35;border:1px solid #D6DBE1}
.btn.tertiary{background:transparent;color:#0B1F35;border:none}
.btn[disabled]{opacity:.45}
.btnwrap.stretch .btn{width:100%}
.alert{border-radius:10px;padding:.75rem 1rem}
.alert p{margin:0}
.alert-info{background:rgba(28,131,225,.1);color:#004280}
.alert-success{background:rgba(33,195,84,.1);color:#177233}
.alert-warning{background:rgba(255,189,69,.2);color:#926C05}
.alert-error{background:rgba(255,43,43,.09);color:#7D353B}
details{border:1px solid #D6DBE1;border-radius:10px;padding:.5rem 1rem;background:transparent}
summary{cursor:pointer}
.exp-body{padding-top:.5rem;display:flex;flex-direction:column;gap:.75rem}
.status{border:1px solid #D6DBE1;border-radius:10px;padding:.75rem}
.tabbar{display:flex;gap:1.5rem;border-bottom:1px solid #D6DBE1;margin-bottom:1rem;overflow-x:auto}
.tab{background:none;border:none;font:inherit;padding:.5rem 0;color:#0B1F35;white-space:nowrap}
.tab.tsel{color:#D92B1F;border-bottom:2px solid #D92B1F}
[role=tabpanel]{display:flex;flex-direction:column;gap:1rem}
.df{overflow-x:auto;border:1px solid #D6DBE1;border-radius:8px;background:#fff}
.df table{border-collapse:collapse;font-size:.875rem;width:100%}
.df th,.df td{border-bottom:1px solid #EEF0F3;padding:.35rem .5rem;text-align:left;white-space:nowrap}
.pills{display:flex;gap:.5rem;flex-wrap:wrap}
.pill{font:inherit;font-size:.875rem;border:1px solid #D6DBE1;border-radius:999px;background:#fff;padding:.25rem .75rem}
.pill.on{border-color:#D92B1F;color:#D92B1F}
hr{border:none;border-top:1px solid #D6DBE1;margin:0}
ul,ol{margin:.25rem 0 .5rem;padding-left:1.25rem}
</style>
"""


class Upload:
    def __init__(self, path: Path | None = None, name: str | None = None, data: bytes | None = None):
        self.name = name or path.name
        self._data = data if data is not None else path.read_bytes()

    def getvalue(self):
        return self._data


def run(clicks=(), sets=None, tabs=None):
    """Один пользовательский шаг: изменение виджетов и/или нажатие кнопок, затем прогон скрипта до стабильного состояния."""
    st.TAB_SELECT.clear()
    st.TAB_SELECT.update(tabs or {})
    for key, value in (sets or {}).items():
        st.session_state[key] = value
        callback, args = st.WIDGET_CALLBACKS.get(key, (None, ()))
        if callback:
            callback(*args)
    for key in clicks:
        known = [b[0] for b in st._buttons_seen]
        assert key in known, f"Кнопка {key} не была на экране: {known}"
        callback, args = st.BUTTON_CALLBACKS.get(key, (None, ()))
        if callback:
            callback(*args)
    st.FIRED.clear()
    st.FIRED.update(clicks)
    statuses: list = []
    for _ in range(5):
        st.reset_render()
        st.DOWNLOADS.clear()
        try:
            exec(APP_CODE, {"__name__": "__main__", "__file__": str(APP_DIR / "app.py")})
        except st.RerunException:
            statuses.extend(x for x in st.LOG if x[0] in ("status", "status_write"))
            st.FIRED.clear()
            continue
        break
    statuses.extend(x for x in st.LOG if x[0] in ("status", "status_write"))
    return statuses


def texts(kind=None):
    return [x[1] for x in st.LOG if kind is None or x[0] == kind]


def alltext():
    return "\n".join(str(x[1]) for x in st.LOG if isinstance(x[1], str))


def buttons():
    return {b[0]: (b[1], b[2], b[3]) for b in st._buttons_seen}


def save(name: str):
    page = f"<!doctype html><html lang=ru><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>{BASE_CSS}</head><body><div data-testid=stMainBlockContainer class=block-container>{st.rendered_html()}</div></body></html>"
    (OUT / f"{name}.html").write_text(page)


def check(condition, message):
    status = "OK " if condition else "FAIL"
    print(f"[{status}] {message}")
    if not condition:
        CHECK_FAILURES.append(message)


CHECK_FAILURES: list[str] = []
EXAMPLE = APP_DIR / "assets" / "examples" / "пример_БТ_кредитная_заявка.docx"
DECISION = "Учитывать каждое нажатие после ошибки тем же событием отправки. Отдельное событие для повторной попытки не создавать."


def fresh():
    st.session_state.clear()
    st.WIDGET_CALLBACKS.clear()
    st.BUTTON_CALLBACKS.clear()
    run()


def xlsx_from_download():
    data = [d for k, d in st.DOWNLOADS.items() if k.startswith("download_v")]
    assert data, "нет кнопки скачивания Excel"
    label, name, payload = data[0]
    return label, name, load_workbook(io.BytesIO(payload))


# ---------------- сценарии ----------------

def main():
    # 1. Пустой экран
    fresh()
    save("01_empty")
    b = buttons()
    check(b["check_button"][1] == "primary", "на пустом экране основное действие — «Проверить требования»")
    check("Чтобы продолжить, заполните: название фичи, продукт, файл бизнес-требований." in alltext(),
          "подсказано, каких данных не хватает")
    check(st.session_state.get("feature") == "", "пример не подставлен в поле фичи")
    run(clicks=["check_button"])
    check(any("Не хватает данных" in t for t in texts("error")), "нажатие без данных даёт понятную ошибку")

    # 2. Неподдерживаемый файл
    run(sets={"feature": "Отправка кредитной заявки", "product": "credits",
              "bt_file": Upload(name="требования.odt", data="текст".encode())})
    run(clicks=["check_button"])
    check(any("не поддерживается" in t and "PDF или DOCX" in t for t in texts("error")), "неподдерживаемый формат: ошибка с действием")
    run(sets={"bt_file": Upload(name="битый.docx", data=b"not a zip")})
    run(clicks=["check_button"])
    check(any("DOCX не открывается" in t for t in texts("error")), "повреждённый DOCX: ошибка с действием")
    save("02_unsupported")

    # 3. PDF без текста (скан)
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(10, 10, 100, 100); c.save()
    run(sets={"bt_file": Upload(name="скан.pdf", data=buf.getvalue())})
    run(clicks=["check_button"])
    check(any("скан" in t.lower() for t in texts("error") + texts("warning")), "скан без текста распознан и объяснён")
    check("card_questions" not in st.rendered_html(), "при ошибке проверки шаги 2–4 скрыты")

    # 4. Учебный сценарий
    run(sets={"bt_file": Upload(EXAMPLE)})
    run(clicks=["check_button"])
    check(any("6 пунктов" in t for t in texts("success")), "документ прочитан, 6 пунктов")
    html = st.rendered_html()
    check("Как учитывать повторное нажатие кнопки после ошибки?" in html, "вопрос о повторной отправке показан")
    check("п. 5, 6" in html and "Бизнес-требования не уточняют" in html, "вопрос показывает пункт БТ и цитату")
    check("продукт" not in " ".join(q.question.lower() for q in st.session_state["questions"].questions),
          "агент не спрашивает о продукте")
    check("Без ответа " in html, "у вопроса без ответа показано, что будет")
    check(buttons()["generate_button"][1] == "primary", "на шаге 3 основное действие — «Сформировать черновик»")
    save("03_questions")

    # Ответ сохраняется рядом с вопросом
    run(sets={"option_q1": "Тем же событием отправки"})
    check("Ответ сохранён" in st.rendered_html(), "после выбора варианта рядом с вопросом видно «Ответ сохранён»")
    check(st.session_state["answer_q1"] == "Тем же событием отправки", "вариант подставлен в ответ")
    run(sets={"answer_q1": ""})
    check("Ответ сохранён" not in st.rendered_html(), "очищенный ответ не считается сохранённым")

    # 5. Черновик: 89 → доработка → 100
    statuses = run(clicks=["generate_button"])
    log = [s[1] for s in statuses]
    check(any("89 из 100" in s for s in log), "первая попытка получает 89 и не проходит")
    check(any("дорабатывает" in s for s in log), "показан этап доработки")
    check(any("Попытка 2 из 3" in s for s in log), "показан номер попытки")
    draft = st.session_state["draft"]
    check([r.score for r in draft["reviews"]] == [89, 100], "оценки попыток 89 и 100")
    check(not draft["reviews"][0].passed, "вариант с 89 не считается прошедшим")
    check(any("с попытки 2" in t and "Версия 1" in t for t in texts("success")), "итог проверки показан")
    save("04_draft_events")
    run(tabs={"События": 1})
    save("05_draft_risks")
    html = st.rendered_html()
    check("Нужно решить." in html and "Вариант агента." in html, "риски показывают решение и вариант агента")
    label, name, wb = xlsx_from_download()
    check(name == "разметка_Отправка_кредитной_заявки_черновик.xlsx", f"имя файла {name}")
    check(wb.sheetnames == ["Events", "Риски"], "листы Events и Риски")
    check(buttons()["download_v1"][1] == "primary", "без введённых решений основное действие — скачать")
    v1_trigger = wb["Events"]["G3"].value

    # 6. Решение по риску
    risks = st.session_state["draft"]["result"].risks
    retry_index = next(i for i, r in enumerate(risks, 1) if "повтор" in r.problem)
    key = f"decision_v1_{retry_index}"
    run(sets={key: DECISION}, tabs={"События": 1})
    check(buttons()["apply_v1"][1] == "primary" and buttons()["download_v1"][1] == "secondary",
          "после ввода решения основное действие — «Применить к разметке»")
    check("Решение введено" in st.rendered_html(), "введённое решение отмечено")
    save("06_decision_typed")
    statuses = run(clicks=["apply_v1"], tabs={"События": 1})
    check(any("пересобирает" in s[1] for s in statuses), "показан этап применения решений")
    draft = st.session_state["draft"]
    check(draft["version"] == 2, "появилась версия 2")
    check(not any("повтор" in r.problem for r in draft["result"].risks), "риск о повторной отправке закрыт")
    problems = [r.problem for r in draft["result"].risks]
    check(len(problems) == len(set(problems)) == 4, f"после пересборки риски не задвоились ({len(problems)})")
    check(any("Решения применены" in t for t in texts("success")), "успех показан и указано, где скачать")
    label, name, wb = xlsx_from_download()
    check("версия 2" in label, f"кнопка скачивания: {label}")
    submit_row = next(r for r in range(2, 10) if wb["Events"].cell(r, 3).value and wb["Events"].cell(r, 6).value == "submit")
    trigger = wb["Events"].cell(submit_row, 7).value
    check("Повторное нажатие после ошибки учитывается этим же событием" in trigger,
          "решение отражено в строке события в новом XLSX")
    check(trigger != v1_trigger, "триггер изменился относительно версии 1")
    applied = [wb["Риски"].cell(r, 7).value for r in range(2, wb["Риски"].max_row + 1)]
    check(any(v and v.startswith("Применено в разметке: Учитывать каждое нажатие") for v in applied),
          "решение записано на листе Риски как применённое")
    check(not st.session_state.get(f"decision_v2_{retry_index}"), "новая версия не содержит старых введённых решений")
    save("07_revision_success")
    run(tabs={"События": 1})
    save("08_revision_success_risks")

    # 7. Сбой повторной проверки: решение с запрещёнными данными
    risks = st.session_state["draft"]["result"].risks
    bad = "Передавать номер телефона клиента в параметрах события"
    run(sets={"decision_v2_1": bad}, tabs={"События": 1})
    statuses = run(clicks=["apply_v2"], tabs={"События": 1})
    draft = st.session_state["draft"]
    check(draft["version"] == 2, "после сбоя версия не изменилась")
    check(any("Решения не применены" in t for t in texts("warning")), "сбой объяснён")
    label, _, _ = xlsx_from_download()
    check(label == "Скачать предыдущую проверенную версию (2)", f"выгрузка подписана как предыдущая: {label}")
    check(st.session_state.get("decision_v2_1") == bad, "введённый текст сохранён для повторной попытки")
    save("09_revision_failure")

    # 8. Смена названия фичи — черновик скрыт
    run(sets={"feature": "Отправка заявки на кредит"})
    check(any("сформирован для прежних вводных" in t for t in texts("warning")), "смена фичи: черновик помечен и скрыт")
    check("card_result" not in st.rendered_html(), "результат старого черновика не показан")
    save("10_stale_feature")
    run(sets={"feature": "Отправка кредитной заявки"})
    check("card_result" in st.rendered_html(), "возврат прежнего названия возвращает черновик")

    # 9. Смена продукта
    run(sets={"product": "cards"})
    check(any("Вводные изменились после проверки" in t for t in texts("warning")), "смена продукта требует новой проверки")
    check("card_questions" not in st.rendered_html() and "card_result" not in st.rendered_html(), "шаги 2–4 скрыты")
    save("11_stale_product")
    run(sets={"product": "credits"})

    # 10. Смена регламента
    st.session_state["regulation_editor"] = st.session_state["regulation_text"] + "\n\nДополнительное правило."
    run(clicks=["__submit_Применить"])
    check(any("регламент" in t for t in texts("warning")), "смена регламента скрывает черновик")
    run(clicks=["__submit_Вернуть встроенную версию"])
    check("card_result" in st.rendered_html(), "возврат регламента возвращает черновик")

    # 11. Смена файла
    other = Upload(name="другие_требования.docx", data=EXAMPLE.read_bytes() + b"")
    run(sets={"bt_file": Upload(APP_DIR / "assets" / "examples" / "пример_БТ_кредитная_заявка.pdf")})
    check(any("файл требований" in t for t in texts("warning")), "смена файла помечена")
    run(sets={"bt_file": Upload(EXAMPLE)})

    # 12. Без вопросов и без рисков
    fresh()
    from docx import Document
    d = Document(); d.add_paragraph("Пользователь выбирает способ получения карты."); b = io.BytesIO(); d.save(b)
    run(sets={"feature": "Способ получения карты", "product": "cards", "bt_file": Upload(name="карта.docx", data=b.getvalue())})
    run(clicks=["check_button"])
    check(any("Уточнений не нужно" in t for t in texts("success")), "без вопросов: понятное сообщение")
    run(clicks=["generate_button"])
    run(tabs={"События": 1})
    check(any("Открытых рисков нет" in t for t in texts("success")), "без рисков: понятное сообщение")
    save("12_no_risks")

    # 13. Оценка 89 во всех попытках — Excel не выдаётся
    import src.mock_llm as mock
    original = mock._review

    def always_89(prompt):
        result = original(prompt)
        result.update(coverage=34, naming=25, triggers=10, duplicates=10, risks=10)
        result["feedback"] = result["feedback"] or ["п. 1: уточните момент показа экрана."]
        return result

    mock._review = always_89
    try:
        fresh()
        run(sets={"feature": "Отправка кредитной заявки", "product": "credits", "bt_file": Upload(EXAMPLE)})
        run(clicks=["check_button"])
        run(clicks=["generate_button"])
        check("draft" not in st.session_state, "при 89 во всех попытках черновика нет")
        check(any("не прошёл проверку" in t for t in texts("error")), "показано, что проверка не пройдена")
        check(not any(k.startswith("download_v") for k in st.DOWNLOADS), "кнопки скачивания нет")
        save("13_score_89")
    finally:
        mock._review = original

    print("\nИтого проблем:", len(CHECK_FAILURES))
    for failure in CHECK_FAILURES:
        print(" -", failure)


if __name__ == "__main__":
    main()
