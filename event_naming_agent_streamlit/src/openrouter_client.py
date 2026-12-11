from __future__ import annotations

import json
import re
import time
from typing import Any

import requests


DEFAULT_FAST_MODEL = "google/gemma-4-26b-a4b-it:free"


class OpenRouterError(RuntimeError):
    pass


class OpenRouterTimeout(OpenRouterError):
    pass


class OpenRouterResponseError(OpenRouterError):
    """Модель ответила, но результат нельзя использовать."""


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if content is None:
        raise OpenRouterResponseError("Модель вернула пустой ответ.")
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                value = part.get("text") or part.get("content")
                if isinstance(value, str):
                    parts.append(value)
                elif isinstance(value, dict) and isinstance(value.get("value"), str):
                    parts.append(value["value"])
        if parts:
            return "\n".join(parts)
        raise OpenRouterResponseError("В ответе модели нет текста с результатом.")
    raise OpenRouterResponseError("Модель вернула ответ в неподдерживаемом формате.")


def _extract_json(content: Any) -> dict[str, Any] | list[Any]:
    if isinstance(content, dict) or (
        isinstance(content, list)
        and all(isinstance(item, dict) and "question" in item for item in content)
    ):
        return content
    cleaned = _content_to_text(content).strip()
    if not cleaned:
        raise OpenRouterResponseError("Модель вернула пустой ответ.")
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError as exc:
                raise OpenRouterResponseError("Модель вернула повреждённый JSON.") from exc
        raise OpenRouterResponseError("Модель не вернула корректный JSON.") from None


def _read_completion(response) -> dict[str, Any] | list[Any]:
    try:
        data = response.json()
        choice = data["choices"][0]
        message = choice["message"]
        if not isinstance(message, dict):
            raise TypeError
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise OpenRouterResponseError("Сервис не вернул результат модели.") from exc
    if choice.get("finish_reason") == "content_filter" or message.get("refusal"):
        raise OpenRouterError("Модель отказалась обработать запрос. Проверьте текст требований.")
    if choice.get("finish_reason") == "length":
        raise OpenRouterResponseError("Модель исчерпала лимит ответа до формирования результата.")
    content = message.get("parsed")
    if not isinstance(content, (dict, list)):
        content = message.get("content")
    result = _extract_json(content)
    if not isinstance(result, (dict, list)):
        raise OpenRouterResponseError("Модель вернула ответ в неподдерживаемом формате.")
    return result


def call_openrouter(*, api_key: str, model: str, system_prompt: str, user_prompt: str, schema: dict[str, Any], timeout: float = 120,
                    max_tokens: int | None = None, fallback_model: str = "") -> dict[str, Any] | list[Any]:
    if not api_key:
        raise OpenRouterError("Не настроен OPENROUTER_API_KEY")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
        "provider": {"sort": "latency"},
        "reasoning": {"enabled": False},
        **({"max_tokens": max_tokens} if max_tokens else {}),
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "event_naming_response", "strict": True, "schema": schema},
        },
    }
    deadline = time.monotonic() + timeout

    def send(body: dict[str, Any], remaining: float):
        return requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "HTTP-Referer": "https://streamlit.app", "X-Title": "Event Naming Agent"},
            json=body,
            timeout=(min(4, remaining / 5), remaining * 0.8),
        )

    fallback = {key: value for key, value in payload.items() if key not in {"response_format", "reasoning"}}
    if model == "openrouter/free":
        default_fallback = DEFAULT_FAST_MODEL
    elif model.endswith(":free"):
        default_fallback = "openrouter/free"
    else:
        default_fallback = model
    fallback["model"] = fallback_model or default_fallback
    fallback["messages"] = [
        payload["messages"][0],
        {"role": "user", "content": user_prompt + "\n\nВерни только JSON по схеме:\n" + json.dumps(schema, ensure_ascii=False)},
    ]
    if max_tokens:
        fallback["max_tokens"] = max_tokens * 2

    last_error: OpenRouterError = OpenRouterTimeout("Модель не ответила вовремя.")
    for index, body in enumerate((payload, fallback)):
        remaining = deadline - time.monotonic()
        if remaining < 1:
            break
        try:
            response = send(body, min(remaining, timeout * 0.7) if index == 0 else remaining)
            code = response.status_code
            if code == 429:
                # У того же маршрута повтор обычно снова упрётся в лимит.
                if index == 0 and fallback["model"] != model:
                    last_error = OpenRouterError("OpenRouter ограничил частоту запросов. Попробуйте позже.")
                    continue
                raise OpenRouterError("OpenRouter ограничил частоту запросов. Попробуйте позже.")
            if code in {408, 502, 503, 504} or (
                code in {400, 404} and index == 0
                and (fallback["model"] != model or any(
                    key in response.text.lower() for key in ("schema", "response_format", "reasoning", "provider", "endpoint")
                ))
            ):
                last_error = OpenRouterResponseError(f"OpenRouter не смог выполнить запрос (HTTP {code}).")
                continue
            if not response.ok:
                raise OpenRouterError(f"OpenRouter отклонил запрос (HTTP {code}).")
            return _read_completion(response)
        except requests.Timeout:
            last_error = OpenRouterTimeout("Модель не ответила вовремя.")
        except requests.RequestException:
            last_error = OpenRouterResponseError("Не удалось связаться с OpenRouter.")
        except OpenRouterResponseError as exc:
            last_error = exc
    raise last_error

