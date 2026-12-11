"""Оформление интерфейса.

Основная тема задана в .streamlit/config.toml: цвета, шрифт, скругления, границы.
Здесь только небольшая надстройка: ширина колонки, карточки шагов, видимый фокус
клавиатуры, подписи «Пример» и индикатор шагов. Селекторы опираются на классы
st-key-*, которые Streamlit добавляет контейнерам с ключом, и на атрибуты
data-testid/data-baseweb. Если они изменятся, интерфейс останется рабочим:
пропадёт только дополнительное оформление.
"""
from __future__ import annotations

from dataclasses import dataclass
from html import escape


ACCENT = "#D92B1F"        # 4.87:1 к белому — подходит и для белого текста на кнопке
TEXT = "#0B1F35"          # 16.6:1 к белому
MUTED = "#5C6878"         # 5.3:1 к фону страницы
FOCUS = "#1A56DB"         # 6.2:1 к белому, кольцо фокуса с отступом
SUCCESS = "#0F7B3E"
WARNING_BG = "#FFF4D6"

CSS = f"""
<style>
:root {{
  --ena-accent: {ACCENT};
  --ena-text: {TEXT};
  --ena-muted: {MUTED};
  --ena-focus: {FOCUS};
  --ena-border: #D6DBE1;
  --ena-card: #FFFFFF;
  --ena-radius: 16px;
}}
[data-testid="stMainBlockContainer"], .block-container {{
  max-width: 1120px;
  padding-top: 2rem;
  padding-bottom: 4rem;
}}
h1 {{ font-size: 2rem !important; line-height: 1.2 !important; letter-spacing: -0.01em; }}
p, li {{ line-height: 1.5; }}

/* Карточки шагов: белый фон на светло-сером фоне страницы */
[class*="st-key-card_"] {{
  background: var(--ena-card);
  border-radius: var(--ena-radius);
  box-shadow: 0 1px 2px rgba(11, 31, 53, 0.06);
}}
[class*="st-key-card_"].ena-muted, [class*="st-key-card_locked"] {{ opacity: .75; }}

/* Заголовок шага */
.ena-step {{ display: flex; gap: .75rem; align-items: flex-start; margin: .25rem 0 .5rem; }}
.ena-step__num {{
  flex: 0 0 2rem; height: 2rem; border-radius: 50%;
  background: var(--ena-text); color: #fff; font-weight: 700;
  display: inline-flex; align-items: center; justify-content: center;
}}
.ena-step__num--done {{ background: {SUCCESS}; }}
.ena-step h3 {{ margin: 0; padding: 0; font-size: 1.25rem; font-weight: 700; color: var(--ena-text); }}
.ena-step p {{ margin: .15rem 0 0; color: var(--ena-muted); font-size: .95rem; }}
.ena-step__tag {{
  display: inline-block; margin-left: .5rem; padding: .05rem .5rem; border-radius: 999px;
  border: 1px solid var(--ena-border); color: var(--ena-muted); font-size: .8rem; font-weight: 500;
  vertical-align: middle;
}}

/* Индикатор шагов */
.ena-steps {{ list-style: none; display: flex; flex-wrap: wrap; gap: .5rem; padding: 0; margin: .5rem 0 1.25rem; }}
.ena-steps li {{
  display: inline-flex; align-items: center; gap: .4rem; padding: .35rem .75rem .35rem .4rem;
  border-radius: 999px; border: 1px solid var(--ena-border); background: #fff;
  color: var(--ena-muted); font-size: .9rem; margin: 0;
}}
.ena-steps li .n {{
  width: 1.5rem; height: 1.5rem; border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; background: #EEF0F3; color: var(--ena-text); font-weight: 700; font-size: .8rem;
}}
.ena-steps li.done {{ color: var(--ena-text); }}
.ena-steps li.done .n {{ background: {SUCCESS}; color: #fff; }}
.ena-steps li.current {{ border-color: var(--ena-text); color: var(--ena-text); font-weight: 600; }}
.ena-steps li.current .n {{ background: var(--ena-accent); color: #fff; }}

/* Пример — отдельный блок вне поля ввода */
.ena-example {{
  margin: .25rem 0 .75rem; padding: .5rem .75rem; border-radius: 10px;
  border: 1px dashed #9AA3AD; background: #FAFBFC; color: var(--ena-text); font-size: .9rem;
}}
.ena-example__label {{
  display: inline-block; margin-right: .5rem; padding: 0 .45rem; border-radius: 6px;
  background: #EEF0F3; color: var(--ena-muted); font-size: .75rem; font-weight: 700;
  text-transform: uppercase; letter-spacing: .04em;
}}
.ena-quote {{
  margin: .25rem 0 .5rem; padding: .4rem .75rem; border-left: 3px solid #9AA3AD;
  background: #F7F8F9; color: var(--ena-text); font-size: .9rem; border-radius: 0 8px 8px 0;
}}
.ena-quote__section {{ display: block; color: var(--ena-muted); font-size: .8rem; }}
.ena-meta {{ color: var(--ena-muted); font-size: .85rem; margin: 0 0 .25rem; }}
.ena-saved {{ color: {SUCCESS}; font-size: .9rem; font-weight: 600; margin: .1rem 0 .5rem; }}
.ena-pending {{ color: var(--ena-muted); font-size: .9rem; margin: .1rem 0 .5rem; }}
.ena-badges {{ display: flex; flex-wrap: wrap; gap: .4rem; margin: .25rem 0 0; }}
.ena-badge {{
  display: inline-block; padding: .1rem .6rem; border-radius: 999px; font-size: .8rem; font-weight: 600;
  background: #EEF0F3; color: var(--ena-text);
}}
.ena-badge--demo {{ background: {WARNING_BG}; color: #6B4A00; }}

/* Граница полей ввода с контрастом не ниже 3:1 */
[data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div,
[data-testid="stFileUploaderDropzone"] {{
  border-color: #7A8591 !important;
}}

/* Видимый фокус клавиатуры для кнопок, вкладок, ссылок и полей */
button:focus-visible, a:focus-visible, [role="tab"]:focus-visible, summary:focus-visible,
[role="radio"]:focus-visible, [role="checkbox"]:focus-visible, [data-testid="stFileUploaderDropzone"]:focus-visible {{
  outline: 3px solid var(--ena-focus) !important;
  outline-offset: 2px !important;
}}
[data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within,
[data-baseweb="select"] > div:focus-within {{
  outline: 3px solid var(--ena-focus) !important;
  outline-offset: 1px;
}}

/* Узкие экраны */
@media (max-width: 640px) {{
  [data-testid="stMainBlockContainer"], .block-container {{ padding-left: 1rem; padding-right: 1rem; padding-top: 1rem; }}
  h1 {{ font-size: 1.5rem !important; }}
  .ena-step h3 {{ font-size: 1.1rem; }}
  .ena-steps li {{ font-size: .8rem; }}
}}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; animation: none !important; }} }}
</style>
"""


@dataclass(frozen=True)
class StepState:
    number: int
    title: str
    state: str  # done | current | todo


def steps_html(steps: list[StepState]) -> str:
    labels = {"done": "готово", "current": "текущий шаг", "todo": "впереди"}
    items = []
    for step in steps:
        mark = "✓" if step.state == "done" else str(step.number)
        current = ' aria-current="step"' if step.state == "current" else ""
        items.append(
            f'<li class="{step.state}"{current}><span class="n" aria-hidden="true">{mark}</span>'
            f'<span>{escape(step.title)}</span>'
            f'<span style="position:absolute;left:-9999px">, {labels[step.state]}</span></li>'
        )
    return '<ol class="ena-steps" aria-label="Шаги работы">' + "".join(items) + "</ol>"


def step_header_html(number: int, title: str, description: str = "", tag: str = "", done: bool = False) -> str:
    tag_html = f'<span class="ena-step__tag">{escape(tag)}</span>' if tag else ""
    num_class = "ena-step__num ena-step__num--done" if done else "ena-step__num"
    mark = "✓" if done else str(number)
    desc = f"<p>{escape(description)}</p>" if description else ""
    return (
        f'<div class="ena-step"><span class="{num_class}" aria-hidden="true">{mark}</span>'
        f'<div><h3>Шаг {number}. {escape(title)}{tag_html}</h3>{desc}</div></div>'
    )


def example_html(text: str, label: str = "Пример") -> str:
    return f'<div class="ena-example"><span class="ena-example__label">{escape(label)}</span>{escape(text)}</div>'


def quote_html(requirement_id: str, text: str, section: str = "") -> str:
    body = escape(text).replace("\n", "<br>")
    section_html = f'<span class="ena-quote__section">{escape(section)}</span>' if section else ""
    return f'<div class="ena-quote">{section_html}<strong>п. {escape(requirement_id)}</strong> — {body}</div>'


def meta_html(text: str) -> str:
    return f'<p class="ena-meta">{escape(text)}</p>'


def saved_html(text: str) -> str:
    return f'<p class="ena-saved" role="status">✓ {escape(text)}</p>'


def pending_html(text: str) -> str:
    return f'<p class="ena-pending" role="status">{escape(text)}</p>'


def badges_html(items: list[tuple[str, str]]) -> str:
    spans = "".join(
        f'<span class="ena-badge{" ena-badge--" + kind if kind else ""}">{escape(text)}</span>' for text, kind in items
    )
    return f'<div class="ena-badges">{spans}</div>'
