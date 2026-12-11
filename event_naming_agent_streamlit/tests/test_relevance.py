from src.parsers import split_requirements
from src.relevance import MAX_ITEMS_FOR_MODEL, assess_document


def assess(text, product="credits"):
    return assess_document(text, split_requirements(text), product)


def test_banking_requirements_pass():
    report = assess("Пользователь открывает экран кредитной заявки. Пользователь нажимает кнопку «Отправить».")
    assert report.ok and len(report.selected) == 2


def test_not_requirements_are_rejected_before_the_model():
    report = assess("Борщ варят из свёклы и капусты. Подавать со сметаной.")
    assert not report.ok
    assert any("не похож на бизнес-требования" in message for message in report.blocking)


def test_non_banking_product_is_rejected():
    report = assess("Пользователь открывает меню кофейни и нажимает кнопку «Заказать».")
    assert any("банковского продукта" in message for message in report.blocking)


def test_only_items_with_actions_go_to_the_model():
    report = assess("Кредит выдаётся на срок до 5 лет. Данные хранятся 3 года. Пользователь нажимает кнопку «Оформить кредит».")
    assert report.ok
    assert [item.text for item in report.selected] == ["Пользователь нажимает кнопку «Оформить кредит»."]
    assert len(report.skipped) == 2 and any("пропущенных" in w for w in report.warnings)


def test_product_mismatch_is_reported():
    report = assess("Пользователь открывает экран кредитной заявки.", product="cards")
    assert report.ok and any("не упоминается выбранный продукт" in w for w in report.warnings)


def test_too_many_items_is_rejected():
    text = " ".join(f"Пользователь нажимает кнопку кредита номер {i}." for i in range(MAX_ITEMS_FOR_MODEL + 1))
    assert any("одну фичу" in message for message in assess(text).blocking)
