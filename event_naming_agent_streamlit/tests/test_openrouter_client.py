import pytest

from src.openrouter_client import OpenRouterError, _extract_json
from src.schemas import QuestionsResponse


def test_extract_json_from_string():
    assert _extract_json('{"status":"ok"}') == {"status": "ok"}


def test_extract_json_from_content_parts():
    content = [{"type": "text", "text": '{"status":"ok","questions":[]}'}]
    assert _extract_json(content) == {"status": "ok", "questions": []}


def test_extract_json_from_dict():
    assert _extract_json({"status": "ok"}) == {"status": "ok"}


def test_empty_content_has_clear_error():
    with pytest.raises(OpenRouterError, match="пустой ответ"):
        _extract_json(None)


@pytest.mark.parametrize("content", ['[]', [], '{"status":"ok","questions":[]}'])
def test_explicit_no_questions_is_success(content):
    response = QuestionsResponse.model_validate(_extract_json(content))
    assert response.status == "ok" and response.questions == []


def test_question_without_id_and_invalid_response():
    from pydantic import ValidationError

    response = QuestionsResponse.model_validate({"questions": [{"question": "Когда отправлять?"}]})
    assert response.questions[0].id == "q1"
    with pytest.raises(ValidationError):
        QuestionsResponse.model_validate({"unexpected": "ошибка"})
