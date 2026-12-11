"""Логика пользовательского пути без зависимостей от Streamlit.

Здесь собраны правила, которые легко проверить тестами: подписи продуктов,
отпечаток вводных для поиска устаревших черновиков, ответы на уточнения
и объединение решений по рискам.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass

from .schemas import STATUS_OK, AgentResponse, ClarificationQuestion, RiskDraft


SKIPPED_ANSWER = "Не знаю — вынести в риски"
MAX_QUESTIONS = 3

# Понятные названия продуктов. Название показывается рядом с кодом, только если код известен.
PRODUCT_NAMES = {
    "cards": "Карты",
    "credits": "Кредиты",
    "deposits": "Вклады",
    "investments": "Инвестиции",
    "payments": "Платежи и переводы",
}


def product_label(code: str | None) -> str:
    if not code:
        return ""
    name = PRODUCT_NAMES.get(code)
    return f"{name} · {code}" if name else code


# ---------- Отпечаток вводных ----------

@dataclass(frozen=True)
class InputsFingerprint:
    feature: str
    product: str
    file_name: str
    file_hash: str
    regulation_hash: str
    note_hash: str = ""

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def digest(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def make_fingerprint(feature: str, product: str | None, file_name: str, file_bytes: bytes | None,
                     regulation_text: str, screenshot_note: str = "") -> InputsFingerprint:
    return InputsFingerprint(
        feature=" ".join((feature or "").split()),
        product=product or "",
        file_name=file_name or "",
        file_hash=digest(file_bytes) if file_bytes else "",
        regulation_hash=digest(regulation_text or ""),
        note_hash=digest(screenshot_note.strip()) if (screenshot_note or "").strip() else "",
    )


# Проверка документа зависит от продукта, файла и регламента. Название фичи и описание
# скриншотов влияют только на черновик, поэтому их смена не требует новой проверки файла.
CHECK_FIELDS = ("product", "file_hash", "regulation_hash")
DRAFT_FIELDS = ("feature", "product", "file_hash", "regulation_hash", "note_hash")


def changed_inputs(old: InputsFingerprint | None, new: InputsFingerprint,
                   fields: tuple[str, ...] = DRAFT_FIELDS) -> list[str]:
    """Возвращает человеческие описания изменившихся вводных."""
    if old is None:
        return []
    changes: list[str] = []
    if "feature" in fields and old.feature != new.feature:
        changes.append(f"название фичи («{old.feature}» → «{new.feature or 'пусто'}»)")
    if "product" in fields and old.product != new.product:
        changes.append(f"продукт ({product_label(old.product)} → {product_label(new.product) or 'не выбран'})")
    if "file_hash" in fields and old.file_hash != new.file_hash:
        if not new.file_hash:
            changes.append(f"файл требований (файл «{old.file_name}» удалён)")
        elif old.file_name != new.file_name:
            changes.append(f"файл требований («{old.file_name}» → «{new.file_name}»)")
        else:
            changes.append(f"содержимое файла «{new.file_name}»")
    if "regulation_hash" in fields and old.regulation_hash != new.regulation_hash:
        changes.append("регламент")
    if "note_hash" in fields and old.note_hash != new.note_hash:
        changes.append("описание скриншотов")
    return changes


def missing_inputs(feature: str, product: str | None, has_file: bool) -> list[str]:
    missing = []
    if not (feature or "").strip():
        missing.append("название фичи")
    if not product:
        missing.append("продукт")
    if not has_file:
        missing.append("файл бизнес-требований")
    return missing


# ---------- Уточнения ----------

_PRODUCT_QUESTION = re.compile(r"(код\w*|выбор\w*|подтверд\w*|утвержд\w*)[^.?]{0,40}(продукт\w*|product)"
                               r"|(продукт\w*|product)[^.?]{0,40}(код\w*|выбра\w*|подтверд\w*|утвержд\w*)",
                               re.IGNORECASE)


def filter_questions(questions: list[ClarificationQuestion]) -> list[ClarificationQuestion]:
    """Убирает вопросы о продукте (он выбран из каталога) и оставляет не больше трёх."""
    kept = [q for q in questions if not _PRODUCT_QUESTION.search(f"{q.question} {q.reason}")]
    return kept[:MAX_QUESTIONS]


def answers_payload(questions: list[ClarificationQuestion], answers: dict[str, str]) -> str:
    """Ответы для модели. Пустой ответ означает «вынести в риски»; примеры сюда не попадают."""
    items = []
    for question in questions:
        answer = (answers.get(question.id) or "").strip()
        items.append({
            "requirement_id": question.requirement_id,
            "question": question.question,
            "answer": answer or SKIPPED_ANSWER,
        })
    return json.dumps(items, ensure_ascii=False, indent=2) if items else ""


# ---------- Риски и решения ----------

def risk_key(risk: RiskDraft) -> str:
    text = " ".join(risk.problem.casefold().split()).rstrip(".?")
    return f"{risk.requirement_id.strip()}|{risk.event_name.strip()}|{text}"


def merge_decisions(previous: list[dict], submitted: list[dict]) -> list[dict]:
    """Объединяет ранее применённые и новые решения; новое решение по тому же риску заменяет старое."""
    merged: dict[str, dict] = {}
    for item in previous + submitted:
        merged[item["key"]] = item
    return list(merged.values())


def decision_items(risks: list[RiskDraft], texts: list[str]) -> list[dict]:
    items = []
    for risk, text in zip(risks, texts, strict=True):
        value = (text or "").strip()
        if value:
            items.append({
                "key": risk_key(risk),
                "requirement_id": risk.requirement_id,
                "event_name": risk.event_name,
                "risk_type": risk.type,
                "question": risk.problem,
                "decision": value,
            })
    return items


def confirmed_reuse_names(decisions: list[dict]) -> set[str]:
    """События-дубли, по которым аналитик принял решение. Только для них агенту разрешено
    сослаться на существующее событие каталога вместо нового."""
    return {d["event_name"] for d in decisions if d.get("risk_type") == "Возможный дубль" and d.get("event_name")}


def model_decisions(decisions: list[dict]) -> list[dict]:
    return [{k: v for k, v in item.items() if k != "key"} for item in decisions]


def reopened_decision(risk: RiskDraft, decisions: list[dict]) -> str:
    """Если риск остался открытым после применения решения, вернуть это решение."""
    key = risk_key(risk)
    for item in decisions:
        if item["key"] == key:
            return item["decision"]
    return ""


def row_status(check: str) -> tuple[str, str]:
    """Статус строки для интерфейса: «Готово» или «Проверить» с причиной."""
    if check.strip().upper() == STATUS_OK:
        return "Готово", ""
    reason = check.split(":", 1)[1].strip() if ":" in check else "нужно согласование"
    return "Проверить", reason


def summary_counts(result: AgentResponse) -> dict[str, int]:
    ready = sum(1 for event in result.events if row_status(event.check)[0] == "Готово")
    return {"events": len(result.events), "ready": ready, "to_check": len(result.events) - ready,
            "risks": len(result.risks)}


def excel_filename(feature: str, normalize) -> str:
    return f"разметка_{normalize(feature)}_черновик.xlsx"


def plural(number: int, one: str, few: str, many: str) -> str:
    """plural(3, "пункт", "пункта", "пунктов") → «3 пункта»."""
    n = abs(number) % 100
    if 11 <= n <= 14:
        word = many
    elif n % 10 == 1:
        word = one
    elif 2 <= n % 10 <= 4:
        word = few
    else:
        word = many
    return f"{number} {word}"


def seconds(value: float) -> str:
    return "меньше 0,1 с" if value < 0.1 else f"{value:.1f} с".replace(".", ",")
