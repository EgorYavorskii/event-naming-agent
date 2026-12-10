from src.parsers import split_requirements
from src.schemas import ClarificationQuestion, RiskDraft
from src.workflow import (
    CHECK_FIELDS, SKIPPED_ANSWER, answers_payload, changed_inputs, decision_items, filter_questions,
    make_fingerprint, merge_decisions, missing_inputs, product_label, row_status,
)


def fp(**overrides):
    values = dict(feature="Отправка заявки", product="credits", file_name="bt.docx", file_bytes=b"1",
                  regulation_text="R", screenshot_note="")
    values.update(overrides)
    return make_fingerprint(**values)


def test_product_label_shows_name_next_to_exact_code():
    assert product_label("credits") == "Кредиты · credits"
    assert product_label("unknown_code") == "unknown_code"


def test_changed_inputs_name_each_change():
    base = fp()
    assert changed_inputs(base, fp()) == []
    assert changed_inputs(base, fp(product="cards"))[0].startswith("продукт")
    assert "название фичи" in changed_inputs(base, fp(feature="Другая"))[0]
    assert changed_inputs(base, fp(file_bytes=b"2")) == ["содержимое файла «bt.docx»"]
    assert changed_inputs(base, fp(regulation_text="R2")) == ["регламент"]
    assert changed_inputs(base, fp(screenshot_note="кнопка")) == ["описание скриншотов"]


def test_feature_rename_does_not_require_new_file_check():
    assert changed_inputs(fp(), fp(feature="Другая"), CHECK_FIELDS) == []


def test_missing_inputs():
    assert missing_inputs("", None, False) == ["название фичи", "продукт", "файл бизнес-требований"]
    assert missing_inputs("Фича", "credits", True) == []


def test_product_questions_are_dropped_and_limit_is_three():
    questions = [ClarificationQuestion(id="p", question="Подтвердите код продукта credits?")] + [
        ClarificationQuestion(id=str(i), question=f"Вопрос {i}?") for i in range(5)
    ]
    kept = filter_questions(questions)
    assert [q.id for q in kept] == ["0", "1", "2"]


def test_skipped_answer_goes_to_risks_and_examples_are_not_saved():
    questions = [ClarificationQuestion(id="q1", requirement_id="5", question="Как учитывать повтор?")]
    assert SKIPPED_ANSWER in answers_payload(questions, {"q1": "  "})
    assert "Тем же событием" in answers_payload(questions, {"q1": "Тем же событием"})
    assert "Пример" not in answers_payload(questions, {})


def test_new_decision_replaces_previous_for_same_risk():
    risk = RiskDraft(number=1, requirement_id="5", event_name="e", type="Неполнота", problem="Как?")
    first = decision_items([risk], ["Старое"])
    second = decision_items([risk], ["Новое"])
    assert [d["decision"] for d in merge_decisions(first, second)] == ["Новое"]
    assert decision_items([risk], [""]) == []


def test_row_status():
    assert row_status("OK") == ("Готово", "")
    assert row_status("Требует согласования: возможный дубль события") == ("Проверить", "возможный дубль события")


def test_split_requirements_keeps_author_numbering_and_joins_pdf_wraps():
    numbered = split_requirements("1. Пользователь открыл экран.\n2. Нажал кнопку\nпродолжение.\n3) Успех.")
    assert [(r.id, r.text) for r in numbered] == [
        ("1", "Пользователь открыл экран."), ("2", "Нажал кнопку продолжение."), ("3", "Успех."),
    ]
    wrapped = split_requirements("После загрузки формы\nпоявляется кнопка. Пользователь нажимает её.")
    assert [r.text for r in wrapped] == ["После загрузки формы появляется кнопка.", "Пользователь нажимает её."]
