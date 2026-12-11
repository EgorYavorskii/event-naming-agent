from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


ALLOWED_ACTIONS = ("view", "click", "select", "submit", "success", "error", "start", "complete")
RISK_TYPES = ("Неоднозначность", "Неполнота", "Расхождение с регламентом", "Возможный дубль")
RISK_OWNERS = ("Продуктовый аналитик", "Системный аналитик", "Владелец каталога", "Информационная безопасность")
STATUS_OK = "OK"
STATUS_NEEDS_REVIEW = "Требует согласования"


class ClarificationQuestion(BaseModel):
    id: str
    requirement_id: str = Field("", description="Номер пункта БТ, к которому относится вопрос, например «5» или «5, 6».")
    affected: str = Field("", description="Какое действие или будущее событие затрагивает вопрос, коротко по-русски.")
    question: str = Field(description="Один вопрос, на который аналитик отвечает одним решением.")
    reason: str = Field("", description="Что изменится в разметке в зависимости от ответа.")
    options: list[str] = Field(default_factory=list, description="2–3 взаимоисключающих варианта, если они следуют из БТ.")
    if_skipped: str = Field("", description="Что агент сделает, если вопрос пропущен.")


class QuestionsResponse(BaseModel):
    status: Literal["ok", "blocked"] = "ok"
    blocked_reason: str = ""
    questions: list[ClarificationQuestion] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_questions(cls, value):
        if isinstance(value, list):
            value = {"questions": value}
        if not isinstance(value, dict):
            return value
        if "questions" not in value and value.get("status") != "blocked":
            raise ValueError("Нет списка вопросов")
        questions = value.get("questions")
        if isinstance(questions, list):
            value = {**value, "questions": [
                {**question, "id": question.get("id") or f"q{index}"}
                if isinstance(question, dict) else question
                for index, question in enumerate(questions, 1)
            ]}
        return value


class EventDraft(BaseModel):
    requirement_id: str
    event_name: str = ""
    product: str = ""
    screen: str = ""
    object: str = ""
    action: str = ""
    trigger: str = ""
    dimensions: str = ""
    check: str = STATUS_NEEDS_REVIEW
    comment: str = ""
    reuses_catalog_event: bool = Field(
        False,
        description="true для существующего события с тем же смыслом и моментом отправки, в том числе при добавлении параметров.",
    )
    catalog_unchanged: bool = False


class RiskDraft(BaseModel):
    number: int
    requirement_id: str = ""
    event_name: str = Field("", description="Имя затронутого события, если оно есть.")
    type: str
    problem: str = Field(description="Одно решение, которое нужно принять, в форме вопроса.")
    agent_suggestion: str = ""
    owner: str = "Системный аналитик"
    analyst_decision: str = ""


class AgentResponse(BaseModel):
    status: Literal["ok", "blocked"] = "ok"
    blocked_reason: str = ""
    events: list[EventDraft] = Field(default_factory=list)
    risks: list[RiskDraft] = Field(default_factory=list)


QUESTIONS_JSON_SCHEMA = QuestionsResponse.model_json_schema()
RESULT_JSON_SCHEMA = AgentResponse.model_json_schema()
