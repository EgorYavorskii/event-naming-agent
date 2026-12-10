"""Учебный сценарий из задания на имитации модели: продукт credits, фича «Отправка кредитной заявки»."""
import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from src import mock_llm as mock
from src.excel_output import APPLIED_PREFIX, build_workbook
from src.parsers import catalog_as_text, numbered_requirements_text, parse_catalog, parse_text_document, split_requirements
from src.prompts import build_generation_prompt, build_questions_prompt, build_risk_revision_prompt
from src.review import PASS_SCORE, generate_reviewed_result
from src.schemas import QuestionsResponse
from src.workflow import answers_payload, confirmed_reuse_names, decision_items, model_decisions

ROOT = Path(__file__).parents[1]
ASSETS = ROOT / "assets"
DECISION = ("Учитывать каждое нажатие после ошибки тем же событием отправки. "
            "Отдельное событие для повторной попытки не создавать.")


@pytest.fixture(scope="module")
def materials():
    catalog = parse_catalog(ASSETS / "existing_events_catalog.xlsx")
    document = parse_text_document(ASSETS / "examples" / "пример_БТ_кредитная_заявка.docx")
    requirements = split_requirements(document.text)
    return {
        "catalog": catalog,
        "requirements": requirements,
        "bt": numbered_requirements_text(requirements),
        "regulation": (ASSETS / "regulation.md").read_text(encoding="utf-8"),
        "template": (ASSETS / "tracking_plan_template.xlsx").read_bytes(),
    }


def run(prompt, materials, **kwargs):
    stages = []
    result, reviews = generate_reviewed_result(
        api_key="", model="m", review_model="m", prompt=prompt, catalog=materials["catalog"].dataframe,
        on_stage=stages.append, product="credits", llm=mock.mock_llm, **kwargs,
    )
    return result, reviews, stages


@pytest.fixture(scope="module")
def first_draft(materials):
    questions = QuestionsResponse.model_validate(mock.mock_llm(
        system_prompt="", schema={},
        user_prompt=build_questions_prompt("Отправка кредитной заявки", "credits", materials["bt"],
                                           materials["regulation"], catalog_as_text(materials["catalog"])),
    ))
    prompt = build_generation_prompt(
        "Отправка кредитной заявки", "credits", materials["bt"], materials["regulation"],
        catalog_as_text(materials["catalog"]), answers_payload(questions.questions, {}),
    )
    result, reviews, stages = run(prompt, materials)
    return {"questions": questions, "prompt": prompt, "result": result, "reviews": reviews, "stages": stages}


def test_requirements_are_numbered_by_sentence(materials):
    assert [r.id for r in materials["requirements"]] == ["1", "2", "3", "4", "5", "6"]


def test_question_is_one_decision_with_requirement_and_not_about_product(first_draft):
    questions = first_draft["questions"].questions
    assert len(questions) == 1
    question = questions[0]
    assert question.requirement_id == "5, 6"
    assert question.affected and question.if_skipped
    assert "продукт" not in question.question.lower()


def test_score_89_is_not_passed_and_rework_is_reported(first_draft):
    scores = [review.score for review in first_draft["reviews"]]
    assert scores == [89, 100]
    assert not first_draft["reviews"][0].passed and PASS_SCORE == 90
    kinds = [stage.kind for stage in first_draft["stages"]]
    assert kinds == ["generate", "review", "failed", "revise", "review", "passed"]


def test_retry_risk_is_open_and_linked_to_event(first_draft):
    risk = next(r for r in first_draft["result"].risks if "повтор" in r.problem)
    assert risk.event_name == "credits_application_form_submit"
    assert risk.requirement_id == "5, 6"
    submit = next(e for e in first_draft["result"].events if e.action == "submit")
    assert submit.check != "OK"


def test_decision_changes_trigger_closes_risk_and_reaches_xlsx(first_draft, materials):
    result = first_draft["result"]
    texts = [DECISION if "повтор" in r.problem else "" for r in result.risks]
    decisions = decision_items(result.risks, texts)
    prompt = build_risk_revision_prompt(
        first_draft["prompt"], [e.model_dump() for e in result.events], model_decisions(decisions),
        [r.model_dump() for r in result.risks],
    )
    updated, reviews, stages = run(prompt, materials, confirmed_reuse=confirmed_reuse_names(decisions),
                                   first_stage="apply")
    assert updated is not None and reviews[-1].passed
    assert stages[0].kind == "apply"
    submit = next(e for e in updated.events if e.action == "submit")
    assert "Повторное нажатие после ошибки учитывается этим же событием" in submit.trigger
    assert not any("повтор" in r.problem for r in updated.risks)
    problems = [r.problem for r in updated.risks]
    assert len(problems) == len(set(problems))

    workbook = load_workbook(io.BytesIO(build_workbook(updated, materials["template"], decisions)))
    events = workbook["Events"]
    row = next(r for r in range(2, 10) if events.cell(r, 6).value == "submit")
    assert "Повторное нажатие после ошибки" in events.cell(row, 7).value
    decisions_column = [workbook["Риски"].cell(r, 7).value for r in range(2, workbook["Риски"].max_row + 1)]
    assert APPLIED_PREFIX + DECISION in decisions_column


def test_forbidden_data_in_decision_fails_recheck(first_draft, materials):
    result = first_draft["result"]
    texts = ["Передавать номер телефона клиента в параметрах" if "повтор" in r.problem else "" for r in result.risks]
    decisions = decision_items(result.risks, texts)
    prompt = build_risk_revision_prompt(
        first_draft["prompt"], [e.model_dump() for e in result.events], model_decisions(decisions),
        [r.model_dump() for r in result.risks],
    )
    updated, reviews, _ = run(prompt, materials)
    assert updated is None
    assert len(reviews) == 3 and all(review.blockers for review in reviews)


def test_reuse_of_catalog_event_needs_analyst_decision(first_draft, materials):
    result = first_draft["result"]
    texts = ["Использовать существующее событие из каталога" if r.type == "Возможный дубль" else "" for r in result.risks]
    decisions = decision_items(result.risks, texts)
    prompt = build_risk_revision_prompt(
        first_draft["prompt"], [e.model_dump() for e in result.events], model_decisions(decisions),
        [r.model_dump() for r in result.risks],
    )
    with_decision, _, _ = run(prompt, materials, confirmed_reuse=confirmed_reuse_names(decisions))
    assert not any(r.type == "Возможный дубль" for r in with_decision.risks)
    without_confirmation, _, _ = run(prompt, materials)
    assert any(r.type == "Возможный дубль" for r in without_confirmation.risks)
