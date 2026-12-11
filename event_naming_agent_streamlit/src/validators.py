from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from .schemas import ALLOWED_ACTIONS, STATUS_NEEDS_REVIEW, STATUS_OK, AgentResponse, RiskDraft


EVENT_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,99}$")
SNAKE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
DIMENSION_PATTERN = re.compile(r"^dimension_([1-9]|1[0-9]|20)=([a-z][a-z0-9_]*)$")
SENSITIVE_TERMS = {
    "client_pin": "ПИН клиента",
    "pin клиента": "ПИН клиента",
    "пин клиента": "ПИН клиента",
    "номер карты": "номер карты",
    "card_number": "номер карты",
    "номер счета": "номер счёта",
    "номер счёта": "номер счёта",
    "телефон": "телефон",
    "phone": "телефон",
    "e-mail": "e-mail",
    "email": "e-mail",
    "фио": "ФИО",
    "full_name": "ФИО",
}


@dataclass
class ValidationReport:
    blocking_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking_errors


def find_sensitive_references(text: str) -> list[str]:
    lowered = text.lower()
    return sorted({label for term, label in SENSITIVE_TERMS.items() if term in lowered})


def validate_inputs(bt_text: str, regulation_text: str, catalog: pd.DataFrame) -> ValidationReport:
    report = ValidationReport()
    if not bt_text.strip():
        report.blocking_errors.append(
            "В файле нет текста, который можно прочитать. Если это скан, сохраните документ "
            "как DOCX или PDF с текстовым слоем."
        )
    if not regulation_text.strip():
        report.blocking_errors.append("Регламент пуст. Откройте вкладку «Регламент» и верните встроенную версию.")
    if catalog.empty:
        report.blocking_errors.append("Каталог событий пуст. Без него агент не проверит дубли.")
    if bt_text.strip() and len(bt_text.strip()) < 40:
        report.warnings.append("Текст бизнес-требований очень короткий. Проверьте, что документ распознан полностью.")
    sensitive = find_sensitive_references(bt_text)
    if sensitive:
        report.warnings.append(
            "В требованиях упомянуты чувствительные данные: " + ", ".join(sensitive)
            + ". Агент не добавит их в параметры событий и вынесет в риски."
        )
    return report


def _catalog_events(catalog: pd.DataFrame) -> dict[str, dict]:
    candidates = [c for c in catalog.columns if str(c).strip().lower() in {"event name", "event_name", "событие", "имя события"}]
    if not candidates:
        return {}
    return {
        str(row[candidates[0]]).strip().lower(): row
        for row in catalog.fillna("").to_dict("records") if str(row[candidates[0]]).strip()
    }


def _extend_catalog_dimensions(existing: str, proposed: list[str]) -> str:
    dimensions: dict[int, str] = {}
    for item in existing.split(";"):
        match = DIMENSION_PATTERN.fullmatch(item.strip())
        if match and not find_sensitive_references(match[2]):
            dimensions[int(match[1])] = match[2]
    for item in proposed:
        match = DIMENSION_PATTERN.fullmatch(item)
        if not match or match[2] in dimensions.values():
            continue
        slot = int(match[1])
        if slot in dimensions:
            family = range(1, 11) if slot <= 10 else range(11, 21)
            slot = next((number for number in family if number not in dimensions), 0)
        if slot:
            dimensions[slot] = match[2]
        else:
            # Keep the collision visible for validation instead of dropping a requested parameter.
            return "; ".join(dict.fromkeys([*(f"dimension_{n}={v}" for n, v in sorted(dimensions.items())), *proposed]))
    return "; ".join(f"dimension_{number}={name}" for number, name in sorted(dimensions.items()))


def validate_agent_result(
    result: AgentResponse,
    catalog: pd.DataFrame,
    confirmed_reuse: set[str] | frozenset[str] = frozenset(),
) -> AgentResponse:
    """Проверяет черновик по регламенту и каталогу.

    Переиспользование сохраняет идентичность, триггер и существующую схему параметров.
    confirmed_reuse поддерживает ранее сохранённые решения аналитика.
    """
    existing = _catalog_events(catalog)
    seen: set[str] = set()
    unique_risks: dict[tuple[str, str], RiskDraft] = {}
    def norm(text: str) -> str:
        return " ".join(text.casefold().split()).rstrip(".?")

    for risk in result.risks:
        # Номера пунктов могут уточняться при пересборке, поэтому одинаковый вопрос — один риск.
        key = (risk.event_name.strip(), norm(risk.problem))
        unique_risks.setdefault(key, risk)
    result.risks = list(unique_risks.values())
    for number, risk in enumerate(result.risks, 1):
        risk.number = number
    next_risk = len(result.risks) + 1

    def add_risk(req_id: str, kind: str, problem: str, suggestion: str = "", event_name: str = "",
                 owner: str = "Системный аналитик") -> None:
        nonlocal next_risk
        if any(norm(r.problem) == norm(problem) for r in result.risks):
            return
        result.risks.append(RiskDraft(
            number=next_risk, requirement_id=req_id, event_name=event_name, type=kind,
            problem=problem, agent_suggestion=suggestion, owner=owner,
        ))
        next_risk += 1

    for event in result.events:
        problems: list[str] = []
        record = existing.get(event.event_name)
        catalog_trigger = str(record.get("Trigger", "")).strip() if record else ""
        identity_matches = bool(record) and all(
            field not in record or str(record[field]).strip() == getattr(event, field.lower())
            for field in ("Product", "Screen", "Object", "Action")
        )
        reuse_confirmed = identity_matches and (
            (bool(catalog_trigger) and norm(event.trigger) == norm(catalog_trigger))
            or (event.reuses_catalog_event and event.event_name in confirmed_reuse)
        )
        event.reuses_catalog_event = reuse_confirmed
        event.catalog_unchanged = False
        if reuse_confirmed and catalog_trigger:
            event.trigger = catalog_trigger
        items = [item.strip() for item in event.dimensions.split(";") if item.strip()]
        parameter_risks = [
            risk for risk in result.risks
            if risk.event_name == event.event_name and risk.type == "Неполнота"
            and re.search(r"(каталог.*не содерж|не хватает.*параметр|отсутств.*dimension)",
                          risk.problem, re.IGNORECASE)
        ]
        forbidden = find_sensitive_references(" ".join([
            event.dimensions, *(risk.agent_suggestion for risk in parameter_risks),
        ]))
        if forbidden:
            items = [item for item in items if not find_sensitive_references(item)]
            add_risk(
                "", "Расхождение с регламентом",
                "Каким разрешённым параметром заменить исключённые данные: " + ", ".join(forbidden) + "?",
                "Оставить только разрешённые параметры.", owner="Информационная безопасность",
            )
        if reuse_confirmed:
            suggested = [
                match for risk in parameter_risks
                for match in re.findall(r"\bdimension_\d+=[a-z][a-z0-9_]*\b", risk.agent_suggestion)
                if not find_sensitive_references(match)
            ]
            extended = _extend_catalog_dimensions(str(record.get("Dimensions", "")), items + suggested)
            invalid = [item for item in items if not DIMENSION_PATTERN.fullmatch(item)]
            event.dimensions = "; ".join(filter(None, [extended, *invalid]))
            original = _extend_catalog_dimensions(str(record.get("Dimensions", "")), [])
            event.catalog_unchanged = event.dimensions == original
        elif forbidden:
            event.dimensions = "; ".join(items)
        if reuse_confirmed and event.event_name not in seen:
            resolved_parameters = {
                match[2] for item in event.dimensions.split(";")
                if (match := DIMENSION_PATTERN.fullmatch(item.strip()))
            }
            def resolved_catalog_risk(risk: RiskDraft) -> bool:
                if risk.event_name != event.event_name:
                    return False
                if risk.type == "Возможный дубль":
                    return True
                names = set(re.findall(r"dimension_\d+=([a-z][a-z0-9_]*)", risk.agent_suggestion))
                allowed = {name for name in names if not find_sensitive_references(name)}
                return risk in parameter_risks and bool(names) and allowed <= resolved_parameters
            result.risks = [
                risk for risk in result.risks
                if not resolved_catalog_risk(risk)
            ]
            if re.fullmatch(r"Требует согласования:\s*(возможный дубль(?: события)?|дубль(?: события)?)\.?",
                            event.check.strip(), flags=re.IGNORECASE):
                event.check = STATUS_OK
        expected = "_".join(part for part in (event.product, event.screen, event.object, event.action) if part)
        if not EVENT_PATTERN.fullmatch(event.event_name):
            problems.append("имя события нарушает формат: только a-z, 0-9 и _, начало с буквы, до 100 символов")
        if event.event_name != expected:
            problems.append("имя события не собрано из Product, Screen, Object и Action")
        if event.action not in ALLOWED_ACTIONS:
            problems.append("Action не входит в разрешённый список")
        if not event.product or not SNAKE_PATTERN.fullmatch(event.product):
            problems.append("Product не указан или записан не в snake_case")
        if not event.screen and not event.object:
            problems.append("Screen и Object пустые одновременно")
        for value, label in ((event.screen, "Screen"), (event.object, "Object")):
            if value and not SNAKE_PATTERN.fullmatch(value):
                problems.append(f"{label} нужно записать в snake_case")
        dimension_items = [x.strip() for x in event.dimensions.split(";") if x.strip()]
        dimension_numbers: list[int] = []
        for item in dimension_items:
            match = DIMENSION_PATTERN.fullmatch(item)
            if not match:
                problems.append(f"параметр записан не по формату dimension_N=name: {item}")
            else:
                dimension_numbers.append(int(match.group(1)))
        if dimension_numbers != sorted(set(dimension_numbers)):
            problems.append("параметры должны идти по возрастанию номера и без повторов")
        sensitive = find_sensitive_references(event.event_name + " " + event.dimensions)
        if sensitive:
            problems.append("в имени или параметрах есть запрещённые данные: " + ", ".join(sensitive))
        if not event.trigger.strip():
            problems.append("не описано, когда отправляется событие")

        in_catalog = bool(event.event_name) and event.event_name in existing
        is_duplicate = bool(event.event_name) and (
            (in_catalog and not reuse_confirmed) or event.event_name in seen
        )
        if is_duplicate:
            event.catalog_unchanged = False
            add_risk(
                event.requirement_id, "Возможный дубль",
                f"Использовать существующее событие {event.event_name} или описать, чем отличается новое?",
                "Если смысл и момент отправки совпадают, использовать событие из каталога.",
                event.event_name, "Владелец каталога",
            )
        seen.add(event.event_name)

        reasons: list[str] = []
        if forbidden:
            reasons.append("запрещённые данные исключены из параметров")
        if problems:
            event.catalog_unchanged = False
            reasons.extend(problems)
            add_risk(
                event.requirement_id, "Расхождение с регламентом",
                f"Как исправить событие {event.event_name or 'без имени'}: " + "; ".join(dict.fromkeys(problems)) + "?",
                event.comment, event.event_name,
            )
        if is_duplicate:
            reasons.append("возможный дубль события")
        model_check = event.check.strip()
        if model_check.upper() != STATUS_OK:
            detail = model_check.split(":", 1)[1].strip() if ":" in model_check else ""
            if detail:
                reasons.insert(0, detail)
            elif not reasons:
                reasons.append("агент не подтвердил все поля")
        if reasons:
            event.check = STATUS_NEEDS_REVIEW + ": " + "; ".join(dict.fromkeys(reasons))
        else:
            event.check = STATUS_OK
    for number, risk in enumerate(result.risks, 1):
        risk.number = number
        if find_sensitive_references(risk.agent_suggestion):
            risk.agent_suggestion = "Исключить запрещённые данные из параметров."
    return result
