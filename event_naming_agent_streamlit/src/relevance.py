"""Локальная проверка документа до обращения к модели.

Агент работает только с бизнес-требованиями к интерфейсу банковского продукта.
Всё, что не похоже на такие требования, отсекается здесь, без затрат токенов.
Из длинного документа модели передаются только пункты с действиями пользователя
или ответами системы, а не весь текст.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .parsers import Requirement


MAX_ITEMS_FOR_MODEL = 60

_ACTION = re.compile(
    r"(пользовател|клиент\w* (нажим|нажал|выбира|открыва|видит|вводит|переход)|экран|кнопк|нажат|нажим|клик|тап\b|"
    r"чекбокс|галочк|переключател|форм[аеуы]|пол[ея] ввода|выбира|выбор |открыва|открыти|показыва|отобража|"
    r"переход|свайп|баннер|вкладк|модальн|попап|разметить|разметк|событи[ея]|успешн|ошибк)",
    re.IGNORECASE,
)
_BANK = re.compile(
    r"(банк|кредит|заём|займ|ипотек|рассрочк|карт[аыуое]\b|карточ|дебетов|счёт|счет[аеу]?\b|счета|вклад|депозит|"
    r"накопит|перевод|платеж|платёж|оплат|сбп|инвест|брокер|облигац|акци[ий]\b|портфел|страхов|кэшбэк|кешбэк|"
    r"бки|кредитн\w+ истор|овердрафт|лимит|валют|бонус|пин клиента|заявк\w* на (кредит|карт|вклад))",
    re.IGNORECASE,
)
PRODUCT_HINTS = {
    "credits": r"(кредит|заём|займ|ипотек|рассрочк|бки)",
    "cards": r"(карт[аыуое]\b|карточ|дебетов|кредитн\w+ карт)",
    "deposits": r"(вклад|депозит|накопит)",
    "investments": r"(инвест|брокер|облигац|акци[ий]\b|портфел)",
    "payments": r"(перевод|платеж|платёж|оплат|сбп)",
}


@dataclass
class RelevanceReport:
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    selected: list[Requirement] = field(default_factory=list)
    skipped: list[Requirement] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking


def _count(pattern: re.Pattern | str, text: str) -> int:
    if isinstance(pattern, str):
        pattern = re.compile(pattern, re.IGNORECASE)
    return len(pattern.findall(text))


def assess_document(text: str, requirements: list[Requirement], product: str | None) -> RelevanceReport:
    report = RelevanceReport()
    if not text.strip():
        return report  # пустой текст объясняет validate_inputs

    report.selected = [item for item in requirements if _ACTION.search(item.text)]
    report.skipped = [item for item in requirements if not _ACTION.search(item.text)]
    bank_hits = _count(_BANK, text)

    if not report.selected:
        report.blocking.append(
            "Документ не похож на бизнес-требования к интерфейсу: в нём не найдено действий пользователя "
            "(открыть экран, нажать кнопку, выбрать вариант) или ответов системы. Модель не вызывалась."
        )
    if bank_hits == 0:
        report.blocking.append(
            "В документе нет признаков банковского продукта (кредит, карта, вклад, перевод, платёж и т. п.). "
            "Агент размечает только требования к банковским продуктам. Модель не вызывалась."
        )
    if len(report.selected) > MAX_ITEMS_FOR_MODEL:
        report.blocking.append(
            f"В документе {len(report.selected)} пунктов с действиями пользователя, агент рассчитан на одну фичу — "
            f"до {MAX_ITEMS_FOR_MODEL} пунктов. Загрузите раздел документа, относящийся к фиче."
        )
    if not report.blocking and product in PRODUCT_HINTS:
        own = _count(PRODUCT_HINTS[product], text)
        others = {code: _count(pattern, text) for code, pattern in PRODUCT_HINTS.items() if code != product}
        best_other = max(others, key=others.get)
        if own == 0 and others[best_other] > 0:
            report.warnings.append(
                f"В требованиях не упоминается выбранный продукт ({product}), зато часто встречается {best_other}. "
                "Проверьте выбор продукта, прежде чем формировать черновик."
            )
    if not report.blocking and report.skipped:
        report.warnings.append(
            f"Модели будут переданы {len(report.selected)} из {len(requirements)} пунктов: в остальных нет действий "
            "пользователя или ответов системы. Список пропущенных — ниже."
        )
    return report
