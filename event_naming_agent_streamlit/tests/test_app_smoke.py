"""Запуск интерфейса через Streamlit AppTest. Пропускается, если Streamlit не установлен."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).parents[1] / "app.py")


def test_first_screen_renders_without_errors():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "Агент нейминга событий"
    assert at.text_input(key="feature").value == ""


def test_check_without_inputs_explains_what_is_missing():
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.button(key="check_button").click().run()
    assert any("Не хватает данных" in e.value for e in at.error)


def test_step_two_accepts_no_questions_without_timing(monkeypatch):
    from docx import Document
    from io import BytesIO
    from src import mock_llm

    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setattr(mock_llm, "mock_llm", lambda **kwargs: [])
    document = Document()
    document.add_paragraph("1. Пользователь открывает экран кредитной заявки.")
    document.add_paragraph("2. Пользователь нажимает кнопку «Отправить» на форме кредитной заявки.")
    data = BytesIO()
    document.save(data)

    at = AppTest.from_file(APP, default_timeout=30).run()
    at.session_state["v_upload"] = {"name": "credits.docx", "data": data.getvalue()}
    at.text_input(key="feature").set_value("Кредитная заявка")
    at.selectbox(key="product").select("credits")
    at.button(key="check_button").click().run()
    at.button(key="find_questions").click().run()
    assert not at.exception
    messages = [item.value for item in at.success]
    assert any("Уточняющих вопросов нет" in message for message in messages)
    assert all("прочитан за" not in message and "подготовлены за" not in message for message in messages)
