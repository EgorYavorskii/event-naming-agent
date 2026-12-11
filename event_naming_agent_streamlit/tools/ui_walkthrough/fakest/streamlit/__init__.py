"""Минимальная имитация API Streamlit для прогона app.py без установленного Streamlit.

Выполняет скрипт как Streamlit (повторный запуск, session_state, колбэки виджетов)
и собирает приблизительный HTML с теми же data-testid/классами, что и настоящий
Streamlit, чтобы проверить CSS темы на широком и узком экране.
"""
from __future__ import annotations

import html as _h
import itertools
from contextlib import contextmanager

# ---------------- состояние ----------------


class _SS(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    def __setattr__(self, k, v):
        self[k] = v

    def __delattr__(self, k):
        del self[k]


session_state = _SS()


class _Secrets:
    def get(self, *a, **k):
        raise FileNotFoundError("no secrets")


secrets = _Secrets()


class RerunException(Exception):
    pass


class StopException(Exception):
    pass


# Драйвер заполняет эти структуры перед запуском
CLICKS: set[str] = set()
TAB_SELECT: dict[str, int] = {}
LOG: list[tuple] = []
_counter = itertools.count()
_stack: list[list[str]] = [[]]
_buttons_seen: list[tuple[str, str, bool]] = []  # (key/label, type, disabled)


def _emit(markup: str):
    _stack[-1].append(markup)


def reset_render():
    RENDERED.clear()
    _stack.clear()
    _stack.append([])
    _buttons_seen.clear()
    LOG.clear()


def rendered_html() -> str:
    return "".join(_stack[0])


@contextmanager
def _block(open_tag: str, close_tag: str):
    _stack.append([])
    try:
        yield
    finally:
        inner = "".join(_stack.pop())
        _emit(open_tag + inner + close_tag)


class _Ctx:
    def __init__(self, open_tag, close_tag):
        self.open_tag, self.close_tag = open_tag, close_tag

    def __enter__(self):
        _stack.append([])
        return self

    def __exit__(self, *exc):
        inner = "".join(_stack.pop())
        _emit(self.open_tag + inner + self.close_tag)
        return False

    # методы-делегаты: col.button(...) и т.п.
    def __getattr__(self, name):
        fn = globals()[name]

        def call(*a, **k):
            with self:
                return fn(*a, **k)
        return call


def rerun():
    raise RerunException()


def stop():
    raise StopException()


def set_page_config(**k):
    pass


# ---------------- текст ----------------

def _md(text: str) -> str:
    import re
    t = _h.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    lines = t.split("\n")
    out, in_list, in_ol = [], False, False
    for line in lines:
        s = line.strip()
        if s.startswith("- "):
            if not in_list:
                out.append("<ul>"); in_list = True
            out.append(f"<li>{s[2:]}</li>"); continue
        if re.match(r"^\d+\. ", s):
            if not in_ol:
                out.append("<ol>"); in_ol = True
            out.append(f"<li>{s.split('. ',1)[1]}</li>"); continue
        if in_list:
            out.append("</ul>"); in_list = False
        if in_ol:
            out.append("</ol>"); in_ol = False
        if s.startswith("#"):
            level = len(s) - len(s.lstrip("#"))
            out.append(f"<h{level+1}>{s.lstrip('#').strip()}</h{level+1}>")
        elif s:
            out.append(f"<p>{s}</p>")
    if in_list: out.append("</ul>")
    if in_ol: out.append("</ol>")
    return "".join(out)


def markdown(text, unsafe_allow_html=False, **k):
    LOG.append(("markdown", text))
    if unsafe_allow_html and text.lstrip().startswith("<"):
        _emit(f'<div data-testid="stMarkdown">{text}</div>')
    else:
        _emit(f'<div data-testid="stMarkdown">{_md(text)}</div>')


def title(text, **k):
    LOG.append(("title", text))
    _emit(f'<h1>{_h.escape(text)}</h1>')


def caption(text, **k):
    LOG.append(("caption", text))
    _emit(f'<div data-testid="stCaptionContainer" class="cap">{_md(text)}</div>')


def divider():
    _emit("<hr>")


def _alert(kind, text, icon=None, **k):
    LOG.append((kind, text))
    _emit(f'<div data-testid="stAlert" class="alert alert-{kind}" role="alert">{_md(text)}</div>')


def error(text, **k): _alert("error", text, **k)
def warning(text, **k): _alert("warning", text, **k)
def success(text, **k): _alert("success", text, **k)
def info(text, **k): _alert("info", text, **k)


# ---------------- контейнеры ----------------

def columns(spec, vertical_alignment="top", **k):
    weights = [1] * spec if isinstance(spec, int) else list(spec)
    level = _stack[-1]
    index = len(level)
    level.append("")
    inners = ["" for _ in weights]

    def finalize():
        parts = "".join(
            f'<div data-testid="stColumn" style="flex:{w} 1 0">{inner}</div>' for w, inner in zip(weights, inners)
        )
        level[index] = f'<div data-testid="stHorizontalBlock" class="cols va-{vertical_alignment}">{parts}</div>'

    out = []
    for i in range(len(weights)):
        class _Col:
            def __enter__(self):
                _stack.append([])
                return self

            def __exit__(self, *exc, idx=i):
                inners[idx] += "".join(_stack.pop())
                finalize()
                return False

            def __getattr__(self, name, idx=i):
                fn = globals()[name]

                def call(*a, **kw):
                    with self:
                        return fn(*a, **kw)
                return call
        out.append(_Col())
    finalize()
    return out


def container(border=False, key=None, **k):
    cls = f"st-key-{key}" if key else ""
    b = " bordered" if border else ""
    return _Ctx(f'<div data-testid="stVerticalBlock" class="{cls}{b} vblock">', "</div>")


def expander(label, expanded=False, **k):
    LOG.append(("expander", label))
    return _Ctx(f'<details data-testid="stExpander" {"open" if expanded else ""}><summary>{_h.escape(label)}</summary><div class="exp-body">',
                "</div></details>")


def tabs(labels):
    LOG.append(("tabs", labels))
    sel = TAB_SELECT.get(labels[0].split(" (")[0], 0)
    bar = "".join(
        f'<button role="tab" aria-selected="{str(i == sel).lower()}" class="tab{" tsel" if i == sel else ""}">{_h.escape(l)}</button>'
        for i, l in enumerate(labels)
    )
    placeholder_index = len(_stack[-1])
    level = _stack[-1]
    level.append("")
    panels = ["" for _ in labels]

    def finalize():
        body = "".join(
            f'<div role="tabpanel" style="{"" if i == sel else "display:none"}">{p}</div>' for i, p in enumerate(panels)
        )
        level[placeholder_index] = f'<div data-testid="stTabs"><div class="tabbar" role="tablist">{bar}</div>{body}</div>'

    out = []
    for i in range(len(labels)):
        class _T:
            def __enter__(self):
                _stack.append([])
                return self

            def __exit__(self, *exc, idx=i):
                panels[idx] += "".join(_stack.pop())
                finalize()
                return False
        out.append(_T())
    finalize()
    return out


class _Status(_Ctx):
    def __init__(self, label):
        super().__init__(f'<div data-testid="stExpander" class="status"><div class="status-label">{_h.escape(label)}</div><div>', "</div></div>")
        self.history = [label]

    def update(self, label=None, state=None, expanded=None):
        if label:
            self.history.append(label)
            LOG.append(("status", label, state))

    def write(self, text):
        LOG.append(("status_write", text))
        _emit(f"<p>{_h.escape(text)}</p>")


def status(label, expanded=False, **k):
    LOG.append(("status", label, None))
    return _Status(label)


@contextmanager
def form(key, border=True, **k):
    with _block('<form data-testid="stForm">', "</form>"):
        yield


# ---------------- виджеты ----------------

def _wkey(key, label):
    return key if key is not None else f"__{label}"


def _label(label):
    return f'<label class="wlabel">{_h.escape(label)}</label>'


def text_input(label, key=None, value="", placeholder=None, max_chars=None, help=None, on_change=None, args=(), **k):
    kk = _wkey(key, label)
    RENDERED.add(kk)
    WIDGET_CALLBACKS[kk] = (on_change, args)
    session_state.setdefault(kk, value)
    v = session_state[kk]
    ph = f' placeholder="{_h.escape(placeholder)}"' if placeholder else ""
    _emit(f'<div class="widget">{_label(label)}<div data-baseweb="input"><input value="{_h.escape(v or "")}"{ph}></div></div>')
    return v


def text_area(label, key=None, value="", height=None, on_change=None, args=(), placeholder=None, help=None, **k):
    kk = _wkey(key, label)
    RENDERED.add(kk)
    session_state.setdefault(kk, value)
    v = session_state[kk]
    WIDGET_CALLBACKS[kk] = (on_change, args)
    hgt = f"height:{height}px" if height else "height:68px"
    _emit(f'<div class="widget">{_label(label)}<div data-baseweb="textarea"><textarea style="{hgt}">{_h.escape(v or "")}</textarea></div></div>')
    return v


def selectbox(label, options, index=0, key=None, format_func=str, placeholder=None, on_change=None, args=(), help=None, **k):
    kk = _wkey(key, label)
    RENDERED.add(kk)
    WIDGET_CALLBACKS[kk] = (on_change, args)
    if kk not in session_state:
        session_state[kk] = None if index is None else list(options)[index]
    v = session_state[kk]
    shown = format_func(v) if v is not None else (placeholder or "")
    cls = "" if v is not None else " ph"
    _emit(f'<div class="widget">{_label(label)}<div data-baseweb="select"><div class="sel{cls}">{_h.escape(shown)}<span class="chev">⌄</span></div></div></div>')
    return v


def pills(label, options, selection_mode="single", key=None, on_change=None, args=(), **k):
    kk = _wkey(key, label)
    RENDERED.add(kk)
    session_state.setdefault(kk, None)
    WIDGET_CALLBACKS[kk] = (on_change, args)
    v = session_state[kk]
    items = "".join(f'<button class="pill{" on" if o == v else ""}">{_h.escape(o)}</button>' for o in options)
    _emit(f'<div class="widget">{_label(label)}<div class="pills">{items}</div></div>')
    return v


def file_uploader(label, type=None, key=None, on_change=None, args=(), **k):
    kk = _wkey(key, label)
    RENDERED.add(kk)
    WIDGET_CALLBACKS[kk] = (on_change, args)
    session_state.setdefault(kk, None)
    v = session_state[kk]
    exts = ", ".join(t.upper() for t in (type or []))
    file_html = f'<div class="file">📄 {_h.escape(v.name)} <span class="cap">{len(v.getvalue())//1024} КБ</span></div>' if v else ""
    _emit(f'<div class="widget">{_label(label)}<section data-testid="stFileUploaderDropzone" class="drop">'
          f'<div><strong>Перетащите файл сюда</strong><br><span class="cap">До 10 МБ · {exts}</span></div>'
          f'<button class="btn secondary">Выбрать файл</button></section>{file_html}</div>')
    return v


def _btn_html(label, type_, disabled, icon):
    dis = " disabled" if disabled else ""
    return f'<button class="btn {type_}"{dis}>{_h.escape(label)}</button>'


def button(label, key=None, type="secondary", disabled=False, on_click=None, args=(), kwargs=None, icon=None,
           width="content", help=None, use_container_width=None, **k):
    if use_container_width is not None:
        raise TypeError("use_container_width устарел — используйте width")
    kk = _wkey(key, label)
    _buttons_seen.append((kk, label, type, disabled))
    BUTTON_CALLBACKS[kk] = (on_click, args)
    w = " stretch" if width == "stretch" else ""
    _emit(f'<div class="btnwrap{w}">{_btn_html(label, type, disabled, icon)}</div>')
    return kk in FIRED


def download_button(label, data=None, file_name=None, mime=None, key=None, type="secondary", width="content", icon=None, **k):
    kk = _wkey(key, label)
    _buttons_seen.append((kk, label, type, False))
    DOWNLOADS[kk] = (label, file_name, data)
    w = " stretch" if width == "stretch" else ""
    _emit(f'<div class="btnwrap{w}">{_btn_html(label, type, False, icon)}</div>')
    return False


def form_submit_button(label, type="secondary", width="content", on_click=None, **k):
    kk = f"__submit_{label}"
    _buttons_seen.append((kk, label, type, False))
    w = " stretch" if width == "stretch" else ""
    _emit(f'<div class="btnwrap{w}">{_btn_html(label, type, False, None)}</div>')
    BUTTON_CALLBACKS[kk] = (on_click, ())
    return kk in FIRED


def dataframe(df, hide_index=False, width="stretch", **k):
    head = "".join(f"<th>{_h.escape(str(c))}</th>" for c in df.columns)
    rows = "".join("<tr>" + "".join(f"<td>{_h.escape(str(v))}</td>" for v in r) + "</tr>" for r in df.itertuples(index=False))
    LOG.append(("dataframe", df))
    _emit(f'<div data-testid="stDataFrame" class="df"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>')


CACHES: dict = {}
RENDERED: set = set()
PREV_RENDERED: set = set()


def cache_data(func=None, **kw):
    """Как st.cache_data: кэш живёт между прогонами скрипта и ключуется аргументами."""
    def deco(f):
        store = CACHES.setdefault(f.__name__, {})

        def wrapper(*args):
            key = repr(args)
            if key not in store:
                store[key] = f(*args)
            return store[key]
        return wrapper
    return deco(func) if func else deco


def cleanup_widgets():
    """Как Streamlit: значение виджета, которого не было на экране в этом прогоне, удаляется."""
    global PREV_RENDERED
    for key in PREV_RENDERED - RENDERED:
        session_state.pop(key, None)
    PREV_RENDERED = set(RENDERED)


WIDGET_CALLBACKS: dict = {}
BUTTON_CALLBACKS: dict = {}
FIRED: set = set()
DOWNLOADS: dict = {}
