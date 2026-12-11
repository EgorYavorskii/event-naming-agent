"""Учебная имитация ответов модели.

Используется, когда ключ OpenRouter не настроен, и в тестах. Имитация не ослабляет
проверку: тестировщик считает баллы по тем же критериям и тем же порогам, что и
настоящая модель, а интерфейс выдаёт Excel только после оценки от 90 без
критических замечаний. Правила намеренно простые и детерминированные:

* агент делит пункты БТ на показ, нажатие/отправку, успех, ошибку и выбор;
* в первой попытке он описывает событие ошибки без момента ответа системы —
  тестировщик ставит 89 из 100, и разметка уходит на доработку;
* решения аналитика применяются к событиям; решение с запрещёнными данными агент
  применяет «как есть», и тестировщик его отклоняет — так проверяется сбой
  повторной проверки.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
from collections import Counter
from typing import Any

from .review import REVIEW_PROMPT
from .schemas import STATUS_NEEDS_REVIEW, STATUS_OK
from .validators import find_sensitive_references


MOCK_MODEL_NAME = "учебная имитация"

_REQ_LINE = re.compile(r"^\[п\. ([^\]]+)\] (.+)$", re.MULTILINE)
_QUOTE = re.compile(r"«([^»]+)»")
_UNSPECIFIED = re.compile(r"не (уточня|определ|указ|описыва)", re.IGNORECASE)
_SENSITIVE_DIMENSION = "dimension_3=client_phone"


# ---------- разбор промпта ----------

def _section(prompt: str, start: str, end: str | None = None) -> str:
    index = prompt.find(start)
    if index < 0:
        return ""
    body = prompt[index + len(start):]
    if end:
        stop = body.find(end)
        if stop >= 0:
            body = body[:stop]
    return body


def _product(prompt: str) -> str:
    match = re.search(r"Код продукта, выбранный аналитиком из каталога: (\S+)", prompt)
    return match.group(1) if match else "product"


def _requirements(prompt: str) -> list[tuple[str, str]]:
    """Пункты вида «[п. N] текст» вместе со строками-продолжениями (подпункты с отступом)."""
    body = _section(prompt, "БИЗНЕС-ТРЕБОВАНИЯ", "\nРЕГЛАМЕНТ:")
    items: list[tuple[str, str]] = []
    for line in body.splitlines():
        match = _REQ_LINE.match(line)
        if match:
            items.append((match.group(1), match.group(2)))
        elif items and line.startswith("    "):
            items[-1] = (items[-1][0], items[-1][1] + "\n" + line.strip())
    return items


def _catalog(prompt: str) -> list[dict[str, str]]:
    body = _section(prompt, "КАТАЛОГ СОБЫТИЙ:\n", "\n\n").strip()
    if not body:
        return []
    return list(csv.DictReader(io.StringIO(body)))


def _json_after(prompt: str, marker: str) -> Any:
    index = prompt.find(marker)
    if index < 0:
        return None
    start = min((i for i in (prompt.find("{", index), prompt.find("[", index)) if i >= 0), default=-1)
    if start < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(prompt[start:])
    except json.JSONDecodeError:
        return None
    return value


def _answers(prompt: str) -> list[dict]:
    body = _section(prompt, "ОТВЕТЫ АНАЛИТИКА НА УТОЧНЕНИЯ:\n", "\n\nПокрой")
    try:
        value = json.loads(body.strip())
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _revision(prompt: str) -> dict | None:
    marker = "ПЕРЕСБОРКА ПО РЕШЕНИЯМ АНАЛИТИКА"
    if marker not in prompt:
        return None
    index = prompt.find('{"previous_events"', prompt.find(marker))
    if index < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(prompt[index:])
    except json.JSONDecodeError:
        return None
    return value


def _ids(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;]", value or "") if part.strip()]


# ---------- агент ----------

def _screen(product: str, catalog: list[dict[str, str]]) -> str:
    screens = Counter(row.get("Screen", "") for row in catalog if row.get("Product") == product and row.get("Screen"))
    return screens.most_common(1)[0][0] if screens else "main"


def _button(requirements: list[tuple[str, str]]) -> str:
    for _, text in requirements:
        if "кнопк" in text.lower():
            quote = _QUOTE.search(text)
            if quote:
                return quote.group(1)
    return ""


def _triggers(button: str, revised: bool) -> dict[str, str]:
    label = f"«{button}»" if button else ""
    return {
        "view": "Пользователь увидел экран после завершения загрузки: "
                + (f"форма и кнопка {label} показаны. " if label else "содержимое показано. ")
                + "На показ индикатора загрузки событие не отправляется.",
        "submit": f"Пользователь нажал кнопку {label or 'отправки'} на заполненной форме. "
                  "Событие отправляется в момент нажатия, до ответа системы.",
        "click": f"Пользователь нажал кнопку {label}. Событие отправляется в момент нажатия.".replace("  ", " "),
        "select": "Пользователь выбрал вариант. Событие отправляется в момент выбора.",
        "success": "Система подтвердила сохранение, и пользователь увидел подтверждение. "
                   "Событие отправляется после ответа системы, а не при нажатии кнопки.",
        "error": (
            "Система вернула ошибку и показала сообщение, пользователь остался на форме. "
            "Событие отправляется после ответа системы, а не при нажатии кнопки."
            if revised else "Пользователь увидел сообщение об ошибке."
        ),
    }


def _classify(text: str) -> str | None:
    lowered = text.lower().split("\n")[0]
    if _UNSPECIFIED.search(lowered):
        return None
    if "ошибк" in lowered:
        return "error"
    if "успеш" in lowered or "подтвержден" in lowered:
        return "success"
    if "чекбокс" in lowered or "галочк" in lowered:
        return "select"
    if "нажима" in lowered or "нажал" in lowered or "клик" in lowered:
        return "submit" if re.search(r"(?<![а-яё])форм", lowered) else "click"
    if "выбира" in lowered or "выбрал" in lowered:
        return "select"
    if any(word in lowered for word in ("открыва", "открыти", "экран", "появляется", "показ")):
        return "view"
    return None


def _stems(text: str) -> set[str]:
    return {word[:5] for word in re.findall(r"[а-яёa-z]{5,}", text.lower())}


def _catalog_match(product: str, action: str, text: str, catalog: list[dict[str, str]]) -> dict[str, str] | None:
    """Ищет в каталоге событие того же продукта и действия с похожим описанием."""
    best, best_score = None, 0
    quotes = {q.lower() for q in re.findall(r"[«“\"]([^»”\"]+)[»”\"]", text)}
    for row in catalog:
        if row.get("Product") != product or row.get("Action") != action:
            continue
        trigger = (row.get("Trigger") or "").lower()
        score = len(_stems(text) & _stems(trigger)) + sum(3 for q in quotes if q in trigger)
        if score > best_score:
            best, best_score = row, score
    return best if best_score >= 2 else None


_OBJECTS = {"view": "", "submit": "form", "click": "button", "select": "option", "success": "", "error": ""}


def _is_retry_question(text: str) -> bool:
    lowered = text.lower()
    return "повтор" in lowered


def _base_plan(prompt: str) -> tuple[list[dict], list[dict], list[tuple[str, str]]]:
    product = _product(prompt)
    catalog = _catalog(prompt)
    requirements = _requirements(prompt)
    screen = _screen(product, catalog)
    revised = "ДОРАБОТКА" in prompt
    triggers = _triggers(_button(requirements), revised)
    catalog_dims = {row.get("Event name"): row.get("Dimensions", "") or "" for row in catalog}

    events: dict[str, dict] = {}
    unspecified: list[tuple[str, str]] = []
    pin_items: list[tuple[str, str]] = []
    for req_id, text in requirements:
        action = _classify(text)
        if action is None:
            if _UNSPECIFIED.search(text):
                unspecified.append((req_id, text))
            continue
        match = _catalog_match(product, action, text, catalog) if action in {"view", "click", "select"} else None
        if match:
            name, event_screen, obj = match["Event name"], match.get("Screen", ""), match.get("Object", "") or ""
            trigger = match.get("Trigger", "") or triggers[action]
        else:
            obj, event_screen = _OBJECTS[action], screen
            name = "_".join(part for part in (product, screen, obj, action) if part)
            trigger = triggers[action]
        if name in events:
            events[name]["requirement_id"] += f", {req_id}"
            continue
        dimensions = catalog_dims.get(name, "")
        if match and "сегмент клиента" in text.lower() and "client_segment" not in dimensions:
            dimensions = "; ".join(filter(None, [dimensions, "dimension_2=client_segment"]))
        events[name] = {
            "requirement_id": req_id, "event_name": name, "product": product, "screen": event_screen,
            "object": obj, "action": action, "trigger": trigger,
            "dimensions": dimensions,
            "check": STATUS_OK, "comment": "", "reuses_catalog_event": bool(match),
        }
        if "пин" in text.lower():
            pin_items.append((req_id, name))

    risks: list[dict] = []
    submit = next((e for e in events.values() if e["action"] in {"submit", "click"}), None)
    error = next((e for e in events.values() if e["action"] == "error"), None)
    for req_id, text in unspecified:
        if _is_retry_question(text) and submit:
            linked = ", ".join(filter(None, [error["requirement_id"] if error else "", req_id]))
            risks.append({
                "number": 0, "requirement_id": linked, "event_name": submit["event_name"], "type": "Неполнота",
                "problem": f"Как учитывать повторное нажатие кнопки после ошибки: тем же событием "
                           f"{submit['event_name']} или отдельным событием?",
                "agent_suggestion": f"Учитывать повторное нажатие тем же событием {submit['event_name']}, "
                                    "отдельное событие не создавать.",
                "owner": "Продуктовый аналитик", "analyst_decision": "",
            })
            submit["check"] = f"{STATUS_NEEDS_REVIEW}: не решено, как учитывать повторную отправку после ошибки"
        else:
            risks.append({
                "number": 0, "requirement_id": req_id, "event_name": "", "type": "Неполнота",
                "problem": f"Какое решение принять по п. {req_id}: «{text.rstrip('.')}»?",
                "agent_suggestion": "", "owner": "Продуктовый аналитик", "analyst_decision": "",
            })
    if pin_items:
        names = ", ".join(name for _, name in pin_items)
        risks.append({
            "number": 0, "requirement_id": ", ".join(req for req, _ in pin_items), "event_name": "",
            "type": "Расхождение с регламентом",
            "problem": f"Требования просят передавать ПИН клиента, а регламент это запрещает. "
                       f"Исключить ПИН из параметров событий {names}?",
            "agent_suggestion": "Не передавать ПИН клиента; оставить сегмент клиента и источник перехода.",
            "owner": "Информационная безопасность", "analyst_decision": "",
        })
    return list(events.values()), risks, requirements


def _apply_decision(events: list[dict], risks: list[dict], decision: dict, catalog: list[dict[str, str]]) -> None:
    text = (decision.get("decision") or decision.get("answer") or "").strip()
    question = decision.get("question", "")
    lowered = text.lower()
    target = next((e for e in events if decision.get("event_name") and e["event_name"] == decision["event_name"]), None)
    if target is None:
        ids = set(_ids(decision.get("requirement_id", "")))
        target = next((e for e in events if ids & set(_ids(e["requirement_id"])) and e["action"] in {"submit", "click"}), None)
        target = target or next((e for e in events if ids & set(_ids(e["requirement_id"]))), None)
    matching_risk = next((r for r in risks if r["problem"] == question), None)
    if matching_risk is None and _is_retry_question(question):
        matching_risk = next((r for r in risks if _is_retry_question(r["problem"])), None)

    if (decision.get("risk_type") == "Расхождение с регламентом" or "ПИН" in question) and not find_sensitive_references(
        text.replace("ПИН", "").replace("пин", "")
    ) and any(word in lowered for word in ("не передава", "исключ", "убрать", "не добавля")):
        if matching_risk:
            risks.remove(matching_risk)
        return

    if len(text.split()) < 3:
        if matching_risk:
            matching_risk["agent_suggestion"] = (
                f"Решение «{text}» не применено: из него неясно, что менять в событии. "
                "Опишите, когда отправлять событие и нужно ли отдельное событие."
            )
        return
    if target is None:
        return
    linked = _ids(target["requirement_id"]) + [i for i in _ids(decision.get("requirement_id", "")) if i not in _ids(target["requirement_id"])]
    target["requirement_id"] = ", ".join(linked)

    if find_sensitive_references(text):
        # Наивное применение: имитирует модель, которая выполнила запрещённое указание.
        target["dimensions"] = "; ".join(filter(None, [target["dimensions"], _SENSITIVE_DIMENSION]))
    elif decision.get("risk_type") == "Возможный дубль" and ("существующ" in lowered or "использ" in lowered):
        target["reuses_catalog_event"] = True
        dims = next((row.get("Dimensions", "") for row in catalog if row.get("Event name") == target["event_name"]), "")
        target["dimensions"] = target["dimensions"] or dims or ""
    elif _is_retry_question(question) and "отдельн" in lowered and not ("тем же" in lowered or "не созда" in lowered):
        retry_name = f"{target['product']}_{target['screen']}_form_retry_submit"
        if not any(e["event_name"] == retry_name for e in events):
            events.append({
                **target, "event_name": retry_name, "object": "form_retry", "action": "submit",
                "trigger": "Пользователь снова нажал кнопку отправки после ошибки сохранения. "
                           f"Первое нажатие учитывается событием {target['event_name']}.",
                "dimensions": "", "check": STATUS_OK, "reuses_catalog_event": False,
            })
    elif _is_retry_question(question):
        target["trigger"] = target["trigger"].rstrip() + (
            " Повторное нажатие после ошибки учитывается этим же событием; "
            "отдельное событие для повторной попытки не отправляется."
        )
    else:
        sentence = text[0].upper() + text[1:]
        target["trigger"] = target["trigger"].rstrip() + " " + sentence.rstrip(".") + "."

    if target["check"].startswith(STATUS_NEEDS_REVIEW) and "повтор" in target["check"] and _is_retry_question(question):
        target["check"] = STATUS_OK
    if decision.get("risk_type") == "Возможный дубль" and target.get("reuses_catalog_event"):
        target["check"] = STATUS_OK
    if matching_risk:
        risks.remove(matching_risk)


def _generate(prompt: str) -> dict:
    revision = _revision(prompt)
    catalog = _catalog(prompt)
    if revision is not None:
        events = copy.deepcopy(revision.get("previous_events", []))
        risks = copy.deepcopy(revision.get("previous_risks", []))
        for decision in revision.get("decisions", []):
            _apply_decision(events, risks, decision, catalog)
    else:
        events, risks, requirements = _base_plan(prompt)
        if not requirements or not events:
            return {"status": "blocked", "blocked_reason": "В требованиях не найдено действий пользователя или ответов системы.",
                    "events": [], "risks": []}
        for answer in _answers(prompt):
            if answer.get("answer") and not answer["answer"].startswith("Не знаю"):
                _apply_decision(events, risks, answer, catalog)
    for number, risk in enumerate(risks, 1):
        risk["number"] = number
    return {"status": "ok", "blocked_reason": "", "events": events, "risks": risks}


def _questions(prompt: str) -> dict:
    requirements = _requirements(prompt)
    if not requirements:
        return {"status": "blocked", "blocked_reason": "В требованиях нет описания действий пользователя.", "questions": []}
    questions = []
    error_id = next((req_id for req_id, text in requirements if _classify(text) == "error"), "")
    for req_id, text in requirements:
        if not _UNSPECIFIED.search(text):
            continue
        if _is_retry_question(text):
            questions.append({
                "id": f"q{len(questions) + 1}",
                "requirement_id": ", ".join(filter(None, [error_id, req_id])),
                "affected": "повторное нажатие кнопки отправки после ошибки",
                "question": "Как учитывать повторное нажатие кнопки после ошибки?",
                "reason": "От ответа зависит, появится ли отдельное событие для повторной попытки.",
                "options": ["Тем же событием отправки", "Отдельным событием повторной отправки"],
                "if_skipped": "Событие отправки останется на согласовании, а вопрос попадёт в риски.",
            })
        else:
            questions.append({
                "id": f"q{len(questions) + 1}", "requirement_id": req_id, "affected": "",
                "question": f"Что нужно учесть по п. {req_id}?",
                "reason": "Пункт требований не даёт однозначного ответа.", "options": [],
                "if_skipped": "Вопрос попадёт в риски.",
            })
    return {"status": "ok", "blocked_reason": "", "questions": questions[:3]}


# ---------- тестировщик ----------

def _review(prompt: str) -> dict:
    draft = _json_after(prompt, "ЧЕРНОВИК ДЛЯ ПРОВЕРКИ (JSON):") or {}
    events = draft.get("events", [])
    risks = draft.get("risks", [])
    requirements = _requirements(prompt)
    catalog_names = {row.get("Event name") for row in _catalog(prompt)}
    revision = _revision(prompt) or {}
    blockers: list[str] = []
    feedback: list[str] = []
    scores = {"coverage": 35, "naming": 25, "triggers": 20, "duplicates": 10, "risks": 10}

    covered = {i for item in events + risks for i in _ids(item.get("requirement_id", ""))}
    for req_id, text in requirements:
        if req_id not in covered:
            scores["coverage"] = max(0, scores["coverage"] - 10)
            feedback.append(f"п. {req_id}: нет события или риска для «{text.rstrip('.')}».")

    for event in events:
        name = event.get("event_name", "")
        req = event.get("requirement_id", "")
        check = event.get("check", "")
        if find_sensitive_references(name + " " + event.get("dimensions", "")):
            blockers.append(f"п. {req}, событие {name}: в параметрах запрещённые данные. Уберите их из разметки.")
            scores["naming"] = max(0, scores["naming"] - 15)
        elif check.startswith(STATUS_NEEDS_REVIEW) and ("формат" in check or "snake_case" in check or "Action" in check):
            scores["naming"] = max(0, scores["naming"] - 5)
            feedback.append(f"п. {req}, событие {name}: исправьте имя по регламенту.")
        action = event.get("action")
        trigger = event.get("trigger", "")
        if action in {"success", "error"} and "после ответа системы" not in trigger:
            penalty = 11 if scores["triggers"] == 20 else 5
            scores["triggers"] = max(0, scores["triggers"] - penalty)
            feedback.append(
                f"п. {req}, событие {name}: укажите, что событие отправляется после ответа системы, а не при нажатии."
            )
        if action in {"click", "submit"} and "в момент нажатия" not in trigger and "нажал" not in trigger:
            scores["triggers"] = max(0, scores["triggers"] - 5)
            feedback.append(f"п. {req}, событие {name}: опишите момент нажатия.")
        if name in catalog_names and check == STATUS_OK and not event.get("reuses_catalog_event"):
            scores["duplicates"] = 0
            blockers.append(f"п. {req}, событие {name}: совпадает с каталогом, но не отмечено как возможный дубль.")

    risk_events = {r.get("event_name") for r in risks if r.get("event_name")}
    for event in events:
        if event.get("event_name") in risk_events and event.get("check") == STATUS_OK:
            scores["risks"] = max(0, scores["risks"] - 5)
            feedback.append(f"событие {event.get('event_name')}: по нему открыт риск, статус OK ставить рано.")

    previous = {e.get("event_name"): e for e in revision.get("previous_events", [])}
    open_problems = {r.get("problem") for r in risks}
    for decision in revision.get("decisions", []):
        name = decision.get("event_name", "")
        before = previous.get(name)
        after = next((e for e in events if e.get("event_name") == name), None)
        changed = before is None or after is None or before != after or len(events) != len(previous)
        explained = decision.get("question") in open_problems
        if not changed and not explained:
            blockers.append(f"Решение «{decision.get('decision')}» не применено к событию {name or 'из риска'}.")

    if sum(scores.values()) < 90 and not feedback and not blockers:
        feedback.append("Проверьте покрытие требований и описание моментов отправки.")
    return {**scores, "blockers": blockers, "feedback": list(dict.fromkeys(feedback))}


def mock_llm(*, api_key: str = "", model: str = "", system_prompt: str, user_prompt: str,
             schema: dict, timeout: int = 0, max_tokens: int | None = None) -> dict:
    """Совместима по сигнатуре с call_openrouter."""
    if system_prompt == REVIEW_PROMPT:
        return _review(user_prompt)
    if "ЭТАП: уточнения" in user_prompt:
        return _questions(user_prompt)
    return _generate(user_prompt)
