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
        st.cleanup_widgets()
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
    st.PREV_RENDERED.clear()
    st.WIDGET_CALLBACKS.clear()
    st.BUTTON_CALLBACKS.clear()
    run()


def xlsx_from_download():
    data = [d for k, d in st.DOWNLOADS.items() if k.startswith("download_v")]
    assert data, "нет кнопки скачивания Excel"
    label, name, payload = data[0]
    return label, name, load_workbook(io.BytesIO(payload))


# ---------------- сценарии ----------------

def docx_bytes(*paragraphs: str) -> bytes:
    from docx import Document
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


LLM_CALLS: list[str] = []


def install_llm_counter():
    import src.mock_llm as mock
    original = mock.mock_llm

    def counted(**kwargs):
        LLM_CALLS.append(kwargs.get("system_prompt", "")[:20])
        return original(**kwargs)

    counted.__name__ = "mock_llm"
    mock.mock_llm = counted


def step():
    return st.session_state.get("step")


def main():
    install_llm_counter()

    # 1. Пустой экран
    fresh()
    save("01_empty")
    b = buttons()
    check(b["check_button"][1] == "primary", "на пустом экране основное действие — «Проверить требования»")
    check("Чтобы продолжить, заполните: название фичи, продукт, файл бизнес-требований." in alltext(),
          "подсказано, каких данных не хватает")
    check(st.session_state.get("feature") == "", "пример не подставлен в поле фичи")
    check(not any(k.startswith("back_") for k in b), "на шаге 1 нет кнопки «Назад»")
    run(clicks=["check_button"])
    check(any("Не хватает данных" in t for t in texts("error")), "нажатие без данных даёт понятную ошибку")

    # 2. Неподдерживаемый, повреждённый, скан
    run(sets={"feature": "Отправка кредитной заявки", "product": "credits",
              "bt_file": Upload(name="требования.odt", data="текст".encode())})
    run(clicks=["check_button"])
    check(any("не поддерживается" in t and "PDF или DOCX" in t for t in texts("error")), "неподдерживаемый формат: ошибка с действием")
    run(sets={"bt_file": Upload(name="битый.docx", data=b"not a zip")})
    run(clicks=["check_button"])
    check(any("DOCX не открывается" in t for t in texts("error")), "повреждённый DOCX: ошибка с действием")
    save("02_unsupported")
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(10, 10, 100, 100); c.save()
    run(sets={"bt_file": Upload(name="скан.pdf", data=buf.getvalue())})
    run(clicks=["check_button"])
    check(any("скан" in t.lower() for t in texts("error") + texts("warning")), "скан без текста распознан и объяснён")
    check(step() == 1, "при ошибке проверки пользователь остаётся на шаге 1")

    # 3. Документ не о банковском продукте и не требования — модель не вызывается
    calls = len(LLM_CALLS)
    run(sets={"bt_file": Upload(name="рецепт.docx", data=docx_bytes(
        "Борщ варят из свёклы, капусты и картофеля.", "Подавать со сметаной и зеленью."))})
    run(clicks=["check_button"])
    check(any("не похож на бизнес-требования" in t for t in texts("error")), "не требования: отказ до модели")
    run(sets={"bt_file": Upload(name="кофейня.docx", data=docx_bytes(
        "Пользователь открывает экран меню кофейни.", "Пользователь нажимает кнопку «Заказать латте»."))})
    run(clicks=["check_button"])
    check(any("нет признаков банковского продукта" in t for t in texts("error")), "не банковский продукт: отказ до модели")
    check(len(LLM_CALLS) == calls, "для неподходящих файлов модель не вызывалась")
    save("03_not_banking")

    # 4. Учебный сценарий: проверка → автопереход на шаг 2
    run(sets={"bt_file": Upload(EXAMPLE)})
    run(clicks=["check_button"])
    check(step() == 2, "после успешной проверки открывается шаг 2")
    check(any("6 пунктов для разметки" in t for t in texts("success")), "документ прочитан, 6 пунктов")
    check(any("Файл прочитан за" in t for t in texts("success")), "показано время чтения")
    html = st.rendered_html()
    check("Как учитывать повторное нажатие кнопки после ошибки?" in html, "вопрос о повторной отправке показан")
    check("п. 5, 6" in html and "Бизнес-требования не уточняют" in html, "вопрос показывает пункт БТ и цитату")
    check("Без ответа " in html, "у вопроса без ответа показано, что будет")
    check("back_2" in buttons() and buttons()["next_2"][1] == "primary", "на шаге 2 есть «Назад» и основное «Далее»")
    save("04_questions")

    # Ответ, возврат на шаг 1 и обратно — данные сохраняются
    run(sets={"option_q1": "Тем же событием отправки"})
    check("Ответ сохранён" in st.rendered_html(), "после выбора варианта рядом с вопросом видно «Ответ сохранён»")
    run(clicks=["back_2"])
    check(step() == 1, "«Назад» с шага 2 ведёт на шаг 1")
    check(st.session_state.get("feature") == "Отправка кредитной заявки", "название фичи сохранилось при возврате")
    check(st.session_state.get("product") == "credits", "продукт сохранился при возврате")
    check("Загружен файл «пример_БТ_кредитная_заявка.docx»" in st.rendered_html(), "загруженный файл виден при возврате")
    check(buttons()["next_1"][1] == "primary", "на шаге 1 после проверки основное действие — «Далее»")
    save("05_back_to_inputs")
    calls = len(LLM_CALLS)
    run(clicks=["next_1"])
    check(step() == 2 and st.session_state.get("answer_q1") == "Тем же событием отправки",
          "ответ на вопрос сохранился после перехода назад и вперёд")
    run(sets={"answer_q1": ""})
    run(clicks=["back_2"])
    run(clicks=["check_button"])
    check(len(LLM_CALLS) == calls, "повторная проверка того же файла берёт вопросы из кэша, без вызова модели")
    check(step() == 2, "после повторной проверки снова шаг 2")

    # 5. Черновик: 89 → доработка → 100, автопереход на шаг 4
    run(clicks=["next_2"])
    check(step() == 3 and "back_3" in buttons(), "шаг 3 открыт, есть «Назад»")
    statuses = run(clicks=["generate_button"])
    log = [s[1] for s in statuses]
    check(any("89 из 100" in s for s in log), "первая попытка получает 89 и не проходит")
    check(any("дорабатывает" in s for s in log), "показан этап доработки")
    draft = st.session_state["draft"]
    check([r.score for r in draft["reviews"]] == [89, 100], "оценки попыток 89 и 100")
    check(step() == 4, "после успешной проверки открывается шаг 4")
    save("06_result_events")
    label, name, wb = xlsx_from_download()
    check(name == "разметка_Отправка_кредитной_заявки_черновик.xlsx", f"имя файла {name}")
    check(wb.sheetnames == ["Events", "Риски"], "листы Events и Риски")
    v1_trigger = wb["Events"]["G3"].value

    # 6. Решение по риску, переход назад и вперёд не теряет текст
    risks = st.session_state["draft"]["result"].risks
    retry_index = next(i for i, r in enumerate(risks, 1) if "повтор" in r.problem)
    key = f"decision_v1_{retry_index}"
    run(sets={key: DECISION}, tabs={"События": 1})
    run(clicks=["back_4"])
    check(step() == 3 and buttons()["next_3"][1] == "primary", "«Назад» с шага 4 ведёт на шаг 3, «Далее» — основное")
    check("Версия 1" in alltext(), "на шаге 3 виден результат проверки")
    run(clicks=["next_3"], tabs={"События": 1})
    check(st.session_state.get(key) == DECISION, "введённое решение сохранилось после перехода назад и вперёд")
    check(buttons()["apply_v1"][1] == "primary", "после ввода решения основное действие — «Применить к разметке»")
    save("07_decision_typed")
    statuses = run(clicks=["apply_v1"], tabs={"События": 1})
    draft = st.session_state["draft"]
    check(draft["version"] == 2 and step() == 4, "появилась версия 2, пользователь остался на шаге 4")
    check(not any("повтор" in r.problem for r in draft["result"].risks), "риск о повторной отправке закрыт")
    problems = [r.problem for r in draft["result"].risks]
    check(len(problems) == len(set(problems)), "после пересборки риски не задвоились")
    label, name, wb = xlsx_from_download()
    submit_row = next(r for r in range(2, 10) if wb["Events"].cell(r, 6).value == "submit")
    trigger = wb["Events"].cell(submit_row, 7).value
    check("Повторное нажатие после ошибки учитывается этим же событием" in trigger and trigger != v1_trigger,
          "решение отражено в строке события в новом XLSX")

    # 7. Сбой повторной проверки
    run(sets={"decision_v2_1": "Передавать номер телефона клиента в параметрах события"}, tabs={"События": 1})
    run(clicks=["apply_v2"], tabs={"События": 1})
    label, _, _ = xlsx_from_download()
    check(label == "Скачать предыдущую проверенную версию (2)", f"выгрузка подписана как предыдущая: {label}")
    check(bool(st.session_state.get("decision_v2_1")), "введённый текст сохранён для повторной попытки")
    save("08_revision_failure")

    # 8. Смена названия фичи после результата
    run(clicks=["back_4"]); run(clicks=["back_3"]); run(clicks=["back_2"])
    run(sets={"feature": "Отправка заявки на кредит"})
    run(clicks=["next_1"]); run(clicks=["next_2"])
    check(step() == 3 and any("сформирован для прежних вводных" in t for t in texts("warning")),
          "смена фичи: черновик помечен и скрыт")
    check("next_3" not in buttons(), "перейти к устаревшему результату нельзя")
    save("09_stale_feature")
    run(clicks=["back_3"]); run(clicks=["back_2"])
    run(sets={"feature": "Отправка кредитной заявки"})
    run(clicks=["next_1"]); run(clicks=["next_2"])
    check("next_3" in buttons(), "возврат прежнего названия возвращает черновик")

    # 9. Смена продукта — назад на шаг 1 с пояснением
    run(clicks=["back_3"]); run(clicks=["back_2"])
    run(sets={"product": "cards"})
    check(any("Вводные изменились после проверки" in t for t in texts("warning")), "смена продукта требует новой проверки")
    check("next_1" not in buttons(), "дальше без новой проверки не пройти")
    run(sets={"product": "credits"})

    # 10. Смена регламента на шаге 4 возвращает к шагу 1
    run(clicks=["next_1"]); run(clicks=["next_2"]); run(clicks=["next_3"])
    st.session_state["regulation_editor"] = st.session_state["regulation_text"] + "\n\nДополнительное правило."
    run(clicks=["__submit_Применить"])
    check(step() == 1 and any("регламент" in t for t in texts("warning")), "смена регламента возвращает к шагу 1")
    run(clicks=["__submit_Вернуть встроенную версию"])

    # 11. Документ пользователя: нумерация Word, подпункты, ПИН
    fresh()
    # Свой документ с нумерацией Word и ПИН клиента: USER_DOC=путь python tools/ui_walkthrough/driver.py
    import os
    user_doc = Path(os.environ.get("USER_DOC", "")) if os.environ.get("USER_DOC") else None
    if user_doc and user_doc.exists():
        run(sets={"feature": "Первый экран оформления кредита", "product": "credits",
                  "bt_file": Upload(user_doc)})
        run(clicks=["check_button"])
        parsed = st.session_state["parsed"]
        ids = [(r.id, r.text.splitlines()[0][:40]) for r in parsed["selected"]]
        check([i for i, _ in ids] == ["1", "2", "3"], f"документ разобран на 3 пункта: {ids}")
        check(all("- пин клиента" in r.text for r in parsed["selected"]), "подпункты остались внутри своего пункта")
        check(all(r.has_image for r in parsed["selected"]), "скриншоты привязаны к пунктам")
        check(any("ПИН клиента" in t for t in texts("warning")), "предупреждение о ПИН клиента")
        save("10_user_doc_step2")
        run(clicks=["next_2"]); run(clicks=["generate_button"])
        run(tabs={"События": 1})
        risks = st.session_state["draft"]["result"].risks
        check(any(r.type == "Расхождение с регламентом" and "ПИН" in r.problem for r in risks),
              "ПИН вынесен в один риск о расхождении с регламентом")
        check(all("client_pin" not in e.dimensions for e in st.session_state["draft"]["result"].events),
              "ПИН не попал в параметры событий")
        save("11_user_doc_risks")

    # 12. Без вопросов и без рисков
    fresh()
    run(sets={"feature": "Способ получения карты", "product": "cards",
              "bt_file": Upload(name="карта.docx", data=docx_bytes("Пользователь выбирает способ получения карты."))})
    run(clicks=["check_button"])
    check(any("Уточнений не нужно" in t for t in texts("success")), "без вопросов: понятное сообщение")
    run(clicks=["next_2"]); run(clicks=["generate_button"])
    run(tabs={"События": 1})
    check(any("Открытых рисков нет" in t for t in texts("success")), "без рисков: понятное сообщение")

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
        run(clicks=["check_button"]); run(clicks=["next_2"]); run(clicks=["generate_button"])
        check("draft" not in st.session_state and step() == 3, "при 89 во всех попытках черновика нет, шаг 3")
        check(any("не прошёл проверку" in t for t in texts("error")), "показано, что проверка не пройдена")
        check(not any(k.startswith("download_v") for k in st.DOWNLOADS), "кнопки скачивания нет")
        save("12_score_89")
    finally:
        mock._review = original

    print("\nИтого проблем:", len(CHECK_FAILURES))
    for failure in CHECK_FAILURES:
        print(" -", failure)


if __name__ == "__main__":
    main()
