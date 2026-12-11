"""Разбор структуры DOCX: автонумерация Word, подпункты, заголовки, скриншоты."""
import io
from pathlib import Path

from docx import Document
from docx.shared import Inches

from src.parsers import (
    catalog_as_text, numbered_requirements_text, parse_catalog, parse_text_document, regulation_excerpt,
    split_requirements,
)

ASSETS = Path(__file__).parents[1] / "assets"
ITEMS = [
    "Нужно разметить открытие 1-го экрана оформления кредита. В дополнительные поля прокидывать:",
    "Нужно разметить клик на кнопку «Выбрать» на 1-ом экране оформления кредита. В дополнительные поля прокидывать:",
    "Нужно разметить клик на чекбокс «Даю согласие на запрос данных в БКИ». В дополнительные поля прокидывать:",
]
BULLETS = ["- пин клиента", "- сегмент клиента", "- источник, из которого клиент пришел на экран"]


class Upload:
    def __init__(self, name, data):
        self.name, self._data = name, data

    def getvalue(self):
        return self._data


def word_numbered_document(with_image: bool = True) -> bytes:
    """Как в реальных БТ: жирный заголовок «3. …», пункты с автонумерацией Word,
    подпункты через перенос строки внутри абзаца, скриншот после пункта."""
    document = Document()
    heading = document.add_paragraph()
    heading.add_run("3. Реальные примеры").bold = True
    picture = ASSETS.parent / "docs" / "preview" / "01_empty_narrow.png"
    for text in ITEMS:
        paragraph = document.add_paragraph(style="List Number")
        run = paragraph.add_run(text)
        for bullet in BULLETS:
            run.add_break()
            run.add_text(bullet)
        if with_image and picture.exists():
            document.add_picture(str(picture), width=Inches(1))
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_word_auto_numbering_gives_one_item_per_numbered_paragraph():
    parsed = parse_text_document(Upload("bt.docx", word_numbered_document()))
    assert [item.id for item in parsed.requirements] == ["1", "2", "3"]
    first = parsed.requirements[0]
    assert first.text.splitlines() == [ITEMS[0], *BULLETS]
    assert first.section == "Реальные примеры"
    assert all(item.has_image for item in parsed.requirements)


def test_heading_with_number_is_not_a_requirement():
    parsed = parse_text_document(Upload("bt.docx", word_numbered_document(with_image=False)))
    assert not any("Реальные примеры" in item.text for item in parsed.requirements)


def test_prompt_keeps_subitems_under_their_item():
    parsed = parse_text_document(Upload("bt.docx", word_numbered_document(with_image=False)))
    text = numbered_requirements_text(parsed.requirements)
    assert text.count("[п. ") == 3
    assert "[п. 1] Нужно разметить открытие" in text and "\n    - пин клиента" in text


def test_typed_numbers_and_bullets_in_plain_text():
    items = split_requirements("2. Требования\n1. Открыть экран кредита.\n- сегмент клиента\n2. Нажать кнопку «Выбрать».")
    assert [(i.id, i.text) for i in items] == [
        ("1", "Открыть экран кредита.\n- сегмент клиента"), ("2", "Нажать кнопку «Выбрать»."),
    ]


def test_plain_prose_is_split_by_sentences_and_bullets_stay_attached():
    items = split_requirements("Пользователь открывает экран. В параметры:\n- сегмент клиента\nСистема показывает успех.")
    assert [i.text for i in items] == ["Пользователь открывает экран.", "В параметры:\n- сегмент клиента",
                                       "Система показывает успех."]


def test_payload_is_trimmed_for_the_model():
    catalog = parse_catalog(ASSETS / "existing_events_catalog.xlsx")
    credits_only = catalog_as_text(catalog, product="credits")
    assert "credits_application_view" in credits_only and "cards_details_view" not in credits_only
    assert len(credits_only) < len(catalog_as_text(catalog)) / 2
    regulation = (ASSETS / "regulation.md").read_text(encoding="utf-8")
    excerpt = regulation_excerpt(regulation)
    assert "## 3. Имя события" in excerpt and "## 6. Dimensions" in excerpt and "## 9. Формат XLSX" not in excerpt
    assert regulation_excerpt("без заголовков") == "без заголовков"
