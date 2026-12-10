import io
from pathlib import Path

from openpyxl import load_workbook

from src.excel_output import APPLIED_PREFIX, EVENT_HEADERS, RISK_HEADERS, build_workbook
from src.schemas import AgentResponse, EventDraft, RiskDraft

TEMPLATE = (Path(__file__).parents[1] / "assets" / "tracking_plan_template.xlsx").read_bytes()
LONG = "Пользователь нажал кнопку «Отправить». " * 6


def build(applied=None):
    result = AgentResponse(
        events=[EventDraft(requirement_id="1", event_name="credits_application_view", product="credits",
                           screen="application", action="view", trigger=LONG, check="Требует согласования: дубль")],
        risks=[RiskDraft(number=1, requirement_id="1", event_name="credits_application_view",
                         type="Неполнота", problem="Когда отправлять?")],
    )
    return load_workbook(io.BytesIO(build_workbook(result, TEMPLATE, applied)))


def test_template_headers_formulas_filter_and_freeze_are_kept():
    wb = build()
    events = wb["Events"]
    assert wb.sheetnames == ["Events", "Риски"]
    assert [c.value for c in events[1]][:9] == EVENT_HEADERS
    assert [c.value for c in wb["Риски"][1]] == RISK_HEADERS
    assert str(events["B2"].value).startswith("=IF(C2")
    assert str(events["A3"].value).startswith("=IF(B3")
    assert events.freeze_panes == "C2" and events.auto_filter.ref
    assert wb["Риски"].freeze_panes == "A2" and wb["Риски"].auto_filter.ref


def test_long_text_gets_taller_row_and_status_is_visible():
    events = build()["Events"]
    assert events.row_dimensions[2].height > 30
    assert events["I2"].value.startswith("Требует согласования")
    assert events["G2"].alignment.wrap_text


def test_open_and_applied_decisions_are_distinguishable():
    wb = build([{"requirement_id": "5", "risk_type": "Неполнота", "question": "Как учитывать повтор?",
                 "event_name": "credits_application_form_submit", "decision": "Тем же событием"}])
    risks = wb["Риски"]
    assert risks["G2"].value in (None, "")
    assert risks["G3"].value == APPLIED_PREFIX + "Тем же событием"
    assert "Событие: credits_application_view" in risks["D2"].value
    assert risks["G1"].comment is not None and wb["Events"]["G1"].comment is not None
    assert any("G2" in str(dv.sqref) for dv in risks.data_validations.dataValidation)
