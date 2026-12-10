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
