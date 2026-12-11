import pandas as pd

from src.schemas import AgentResponse, EventDraft, RiskDraft
from src.validators import find_sensitive_references, validate_agent_result


def test_sensitive_pin_is_detected():
    assert "ПИН клиента" in find_sensitive_references("Передавать client_pin")


def test_valid_event_stays_ok():
    result = AgentResponse(events=[EventDraft(requirement_id="1", event_name="credits_application_view", product="credits", screen="application", action="view", trigger="Пользователь увидел экран после загрузки данных.", dimensions="", check="OK")])
    checked = validate_agent_result(result, pd.DataFrame({"Event name": []}))
    assert checked.events[0].check == "OK"


def test_duplicate_becomes_risk():
    result = AgentResponse(events=[EventDraft(requirement_id="1", event_name="credits_application_view", product="credits", screen="application", action="view", trigger="Экран показан.", check="OK")])
    checked = validate_agent_result(result, pd.DataFrame({"Event name": ["credits_application_view"]}))
    assert checked.events[0].check.startswith("Требует согласования")
    assert any(r.type == "Возможный дубль" for r in checked.risks)


def test_sensitive_dimension_is_rejected():
    result = AgentResponse(events=[EventDraft(requirement_id="1", event_name="credits_application_view", product="credits", screen="application", action="view", trigger="Экран показан.", dimensions="dimension_1=client_pin", check="OK")])
    checked = validate_agent_result(result, pd.DataFrame({"Event name": []}))
    assert checked.events[0].check.startswith("Требует согласования")


def test_catalog_match_and_extension_keep_existing_slots():
    catalog = pd.DataFrame([
        {"Event name": "credits_application_view", "Trigger": "Экран показан.",
         "Dimensions": "dimension_1=entry_point; dimension_2=client_segment"},
        {"Event name": "credits_application_bki_consent_select", "Trigger": "Отметка установлена.",
         "Dimensions": "dimension_1=entry_point"},
    ])
    view = EventDraft(requirement_id="1", event_name="credits_application_view",
                      product="credits", screen="application", action="view",
                      trigger="Экран показан.", dimensions="dimension_4=client_segment; dimension_5=entry_point",
                      check="OK")
    consent = EventDraft(requirement_id="3", event_name="credits_application_bki_consent_select",
                         product="credits", screen="application", object="bki_consent", action="select",
                         trigger="Отметка установлена.", dimensions="dimension_1=client_segment",
                         check="OK")
    risks = [
        RiskDraft(number=1, type="Возможный дубль", problem="Использовать существующее?", event_name=view.event_name),
        RiskDraft(number=2, type="Неполнота", problem="Каталог не содержит параметр.",
                  agent_suggestion="Добавить dimension_1=client_segment и dimension_3=client_pin",
                  event_name=consent.event_name),
    ]
    result = validate_agent_result(AgentResponse(events=[view, consent], risks=risks), catalog)
    assert view.catalog_unchanged
    assert consent.reuses_catalog_event and not consent.catalog_unchanged
    assert view.dimensions == consent.dimensions == "dimension_1=entry_point; dimension_2=client_segment"
    assert [risk.type for risk in result.risks] == ["Расхождение с регламентом"]

    conflict = view.model_copy(update={"trigger": "Пользователь покинул экран."})
    checked = validate_agent_result(AgentResponse(events=[conflict]), catalog)
    assert not conflict.catalog_unchanged
    assert any(risk.type == "Возможный дубль" for risk in checked.risks)

