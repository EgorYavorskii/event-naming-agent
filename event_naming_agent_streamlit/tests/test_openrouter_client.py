import pytest

from src.openrouter_client import DEFAULT_FAST_MODEL, OpenRouterError, _extract_json, call_openrouter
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


@pytest.mark.parametrize("reason", ["stop", "length"])
def test_empty_provider_reply_recovers_with_available_model(monkeypatch, reason):
    from unittest.mock import Mock

    empty = Mock(status_code=200, ok=True)
    empty.json.return_value = {"choices": [{"finish_reason": reason, "message": {"content": None}}]}
    good = Mock(status_code=200, ok=True)
    good.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": '{"events":[{}]}'}}]}
    post = Mock(side_effect=[empty, good])
    monkeypatch.setattr("src.openrouter_client.requests.post", post)

    result = call_openrouter(
        api_key="test", model="openrouter/free", system_prompt="", user_prompt="БТ",
        schema={"type": "object"}, timeout=30, max_tokens=3400,
    )
    assert result == {"events": [{}]}
    first, second = [call.kwargs for call in post.call_args_list]
    assert first["json"]["reasoning"] == {"enabled": False}
    assert second["json"]["model"] == DEFAULT_FAST_MODEL
    assert second["json"]["max_tokens"] == 6800
    assert "response_format" not in second["json"]
    assert all(sum(call["timeout"]) <= 30 for call in (first, second))
