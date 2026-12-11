from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from docx import Document
from pypdf import PdfReader


@dataclass
class Requirement:
    id: str
    text: str
    section: str = ""
    has_image: bool = False


@dataclass
class ParsedDocument:
    text: str
    images: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    requirements: list[Requirement] = field(default_factory=list)


@dataclass
class CatalogData:
    dataframe: pd.DataFrame
    source_name: str
    workbook_bytes: bytes | None = None
    warnings: list[str] = field(default_factory=list)


def _read_bytes(uploaded_file) -> bytes:
    if hasattr(uploaded_file, "getvalue"):
        return uploaded_file.getvalue()
    if isinstance(uploaded_file, bytes):
        return uploaded_file
    return Path(uploaded_file).read_bytes()


def _name(uploaded_file) -> str:
    return getattr(uploaded_file, "name", str(uploaded_file))


def parse_text_document(uploaded_file) -> ParsedDocument:
    name = _name(uploaded_file)
    suffix = Path(name).suffix.lower()
    data = _read_bytes(uploaded_file)
    if suffix == ".txt":
        for encoding in ("utf-8", "cp1251"):
            try:
                text = data.decode(encoding)
            except UnicodeDecodeError:
                continue
            return ParsedDocument(text=text, requirements=split_requirements(text))
        raise ValueError("Не удалось определить кодировку TXT-файла")
    if suffix == ".pdf":
        return _parse_pdf(data)
    if suffix == ".docx":
        return _parse_docx(data)
    raise ValueError(
        f"Формат {suffix or 'без расширения'} не поддерживается. Загрузите бизнес-требования в PDF или DOCX."
    )


def _parse_pdf(data: bytes) -> ParsedDocument:
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # pypdf поднимает разные исключения для повреждённых файлов
        raise ValueError("PDF не открывается. Сохраните документ заново и загрузите ещё раз.") from exc
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    text = "\n".join(page for page in pages if page)
    warnings = [] if text.strip() else ["В PDF нет текстового слоя: похоже, это скан. Агент такой файл не прочитает."]
    words = re.findall(r"\S+", text)
    if words and sum(len(w) for w in words) / len(words) > 14:
        warnings.append(
            "Похоже, при чтении PDF потерялись пробелы между словами. Проверьте пункты требований ниже; "
            "если текст искажён, загрузите тот же документ в DOCX."
        )
    return ParsedDocument(text=text, warnings=warnings, requirements=split_requirements(text))


# ---------- DOCX: структура документа, а не сплошной текст ----------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _int_attr(element, name: str, default: int = 0) -> int:
    if element is None:
        return default
    value = element.get(_W + name)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _numbering_formats(document) -> dict[int, dict[int, tuple[int, str]]]:
    """numId → {уровень: (начальное значение, формат)} из numbering.xml."""
    try:
        root = document.part.numbering_part.element
    except (NotImplementedError, KeyError, AttributeError):
        return {}
    abstract: dict[int, dict[int, tuple[int, str]]] = {}
    for item in root.findall(_W + "abstractNum"):
        levels = {}
        for level in item.findall(_W + "lvl"):
            fmt = level.find(_W + "numFmt")
            levels[_int_attr(level, "ilvl")] = (
                _int_attr(level.find(_W + "start"), "val", 1),
                fmt.get(_W + "val") if fmt is not None else "decimal",
            )
        abstract[_int_attr(item, "abstractNumId")] = levels
    result = {}
    for num in root.findall(_W + "num"):
        abstract_id = _int_attr(num.find(_W + "abstractNumId"), "val", -1)
        result[_int_attr(num, "numId")] = abstract.get(abstract_id, {})
    return result


def _paragraph_numbering(paragraph, style) -> tuple[int, int] | None:
    for ppr in (paragraph._p.pPr, getattr(style.element, "pPr", None) if style is not None else None):
        if ppr is None or ppr.numPr is None:
            continue
        num_id = ppr.numPr.numId.val if ppr.numPr.numId is not None else None
        level = ppr.numPr.ilvl.val if ppr.numPr.ilvl is not None else 0
        if num_id:
            return int(num_id), int(level)
    return None


def _format_number(value: int, fmt: str) -> str:
    if fmt in ("lowerLetter", "upperLetter"):
        letter = "abcdefghijklmnopqrstuvwxyz"[(value - 1) % 26]
        return letter.upper() if fmt == "upperLetter" else letter
    if fmt in ("bullet", "none"):
        return ""
    return str(value)


def _is_heading(paragraph, style_obj, text: str) -> bool:
    style = (style_obj.name if style_obj is not None and style_obj.name else "").lower()
    if style.startswith(("heading", "заголовок", "title")):
        return True
    runs = [run for run in paragraph.runs if run.text.strip()]
    short = len(text) <= 80 and "\n" not in text.strip()
    return short and bool(runs) and all(run.bold for run in runs) and not text.rstrip().endswith((".", ":", ";"))


def _parse_docx(data: bytes) -> ParsedDocument:
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("DOCX не открывается. Сохраните документ в Word заново и загрузите ещё раз.") from exc
    formats = _numbering_formats(document)
    # Поиск стиля в python-docx перебирает все стили на каждый абзац; на длинных документах
    # это основная часть времени. Берём стили один раз.
    styles = {style.style_id: style for style in document.styles if style.type == 1}
    default_style = next((st for st in styles.values() if st.element.default), None)
    counters: dict[int, dict[int, int]] = {}
    blocks: list[dict] = []
    for child in document.element.body.iterchildren():
        if child.tag == _W + "p":
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            has_image = bool(child.xpath(".//*[local-name()='pic' or local-name()='imagedata']"))
            if not text:
                if has_image and blocks:
                    blocks[-1]["has_image"] = True
                continue
            ppr = child.pPr
            style_id = ppr.pStyle.val if ppr is not None and ppr.pStyle is not None else None
            style = styles.get(style_id, default_style) if style_id else default_style
            numbering = _paragraph_numbering(paragraph, style)
            label = ""
            if numbering:
                num_id, level = numbering
                levels = formats.get(num_id, {})
                state = counters.setdefault(num_id, {})
                start, _ = levels.get(level, (1, "decimal"))
                state[level] = state.get(level, start - 1) + 1
                for deeper in [k for k in state if k > level]:
                    del state[deeper]
                parts = [_format_number(state[k], levels.get(k, (1, "decimal"))[1]) for k in sorted(state) if k <= level]
                label = ".".join(part for part in parts if part)
                kind = "item" if label else "bullet"
            elif _is_heading(paragraph, style, text):
                kind = "heading"
            else:
                kind = "text"
            blocks.append({"kind": kind, "label": label, "text": text, "has_image": has_image})
        elif child.tag == _W + "tbl":
            table = Table(child, document)
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    value = cell.text.strip()
                    if value and (not cells or cells[-1] != value):
                        cells.append(value)
                if cells:
                    blocks.append({"kind": "text", "label": "", "text": " | ".join(cells), "has_image": False})

    images = [n for n in zipfile.ZipFile(io.BytesIO(data)).namelist() if n.startswith("word/media/")]
    text = "\n".join(block["text"] for block in blocks)
    requirements = _requirements_from_blocks(blocks)
    warnings = []
    if images:
        linked = sum(1 for item in requirements if item.has_image)
        warnings.append(
            f"В документе изображений: {len(images)}"
            + (f"; пунктов со скриншотами: {linked}" if linked else "")
            + ". Агент читает только текст: если на скриншоте важная деталь, опишите её в поле ниже."
        )
    return ParsedDocument(text=text, images=images, warnings=warnings, requirements=requirements)


def _requirements_from_blocks(blocks: list[dict]) -> list[Requirement]:
    """Пункт требований = нумерованный абзац Word или строка с номером в тексте.

    Подпункты-маркеры, перенос строки и ненумерованные абзацы после пункта остаются
    частью этого пункта. Заголовки разделов в пункты не попадают.
    """
    explicit = [(_EXPLICIT_NUMBER.match(b["text"]) if b["kind"] in ("text", "heading") else None) for b in blocks]
    for block, match in zip(blocks, explicit):
        if match and block["kind"] == "text" and not _looks_like_heading(match.group(2)):
            block["kind"], block["label"], block["text"] = "item", match.group(1), match.group(2).strip()
        elif match and _looks_like_heading(match.group(2)):
            block["kind"] = "heading"
    if not any(block["kind"] == "item" for block in blocks):
        sentences: list[Requirement] = []
        section = ""
        for block in blocks:
            if block["kind"] == "heading":
                section = block["text"]
                continue
            for item in split_requirements(block["text"]):
                sentences.append(Requirement(str(len(sentences) + 1), item.text, section, block["has_image"]))
        return sentences

    items: list[Requirement] = []
    section = ""
    seen: dict[str, int] = {}
    current: Requirement | None = None
    loose = 0
    for block in blocks:
        if block["kind"] == "heading":
            section = re.sub(r"^\s*\d+(?:\.\d+)*[.)]?\s*", "", block["text"]).strip() or block["text"]
            current = None  # текст после заголовка — уже не продолжение пункта
            continue
        continues = current is not None and (
            block["kind"] == "bullet" or _BULLET.match(block["text"]) or current.text.rstrip().endswith(":")
        )
        if block["kind"] in ("text", "bullet") and not continues:
            # Ненумерованный абзац — отдельный фрагмент; фильтр релевантности решит, нужен ли он модели.
            loose += 1
            items.append(Requirement(f"абз. {loose}", _normalize_item_text(block["text"]), section, block["has_image"]))
            current = None
            continue
        if block["kind"] == "item":
            label = block["label"]
            if label in seen:  # нумерация началась заново в другом разделе
                seen[label] += 1
                label = f"{label}-{seen[label]}"
            else:
                seen[label] = 1
            current = Requirement(label, _normalize_item_text(block["text"]), section, block["has_image"])
            items.append(current)
        elif current is not None:
            current.text += "\n" + _normalize_item_text(block["text"])
            current.has_image = current.has_image or block["has_image"]
    return items


def _looks_like_heading(text: str) -> bool:
    words = text.split()
    return len(words) <= 6 and not text.rstrip().endswith((".", ":", ";")) and not _ACTION_HINT.search(text)


def _normalize_item_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def parse_catalog(uploaded_file) -> CatalogData:
    name = _name(uploaded_file)
    suffix = Path(name).suffix.lower()
    data = _read_bytes(uploaded_file)
    if suffix == ".csv":
        decoded = None
        for encoding in ("utf-8-sig", "cp1251"):
            try:
                decoded = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            raise ValueError("Не удалось определить кодировку CSV")
        dialect = csv.Sniffer().sniff(decoded[:4096], delimiters=",;\t")
        frame = pd.read_csv(io.StringIO(decoded), sep=dialect.delimiter)
        return CatalogData(frame, name)
    if suffix == ".xlsx":
        excel = pd.ExcelFile(io.BytesIO(data))
        sheet = "Events" if "Events" in excel.sheet_names else excel.sheet_names[0]
        frame = pd.read_excel(io.BytesIO(data), sheet_name=sheet)
        warnings = []
        if "Events" not in excel.sheet_names:
            warnings.append(f"Лист Events не найден; для проверки дублей используется лист «{sheet}».")
        return CatalogData(frame, name, workbook_bytes=data, warnings=warnings)
    raise ValueError("Каталог должен быть в XLSX или CSV")


CATALOG_COLUMNS = ["Event name", "Product", "Screen", "Object", "Action", "Trigger", "Dimensions", "Dimension schema"]


def catalog_as_text(catalog: CatalogData, max_rows: int = 500, product: str | None = None) -> str:
    """Каталог для модели. С указанным продуктом — только его строки: имена событий начинаются
    с кода продукта, поэтому дубли с другими продуктами невозможны, а промпт короче в разы."""
    frame = catalog.dataframe.fillna("")
    if product and "Product" in frame.columns:
        frame = frame[frame["Product"].astype(str).str.strip() == product]
    columns = [c for c in CATALOG_COLUMNS if c in frame.columns] or list(frame.columns)
    return frame[columns].head(max_rows).to_csv(index=False)


def regulation_excerpt(regulation: str, keywords: tuple[str, ...] = ("Имя события", "Action", "Trigger", "Dimensions")) -> str:
    """Короткая выдержка регламента для этапа уточнений: разделы об имени, действии,
    моменте отправки и параметрах. Если заголовки изменены, возвращается весь текст."""
    sections = re.split(r"(?m)^(?=## )", regulation)
    kept = [section for section in sections if section.startswith("## ") and any(k in section.splitlines()[0] for k in keywords)]
    return "\n".join(kept).strip() if kept else regulation


def normalize_feature_filename(feature_name: str) -> str:
    value = re.sub(r"[^0-9A-Za-zА-Яа-яЁё_-]+", "_", feature_name.strip())
    value = re.sub(r"_+", "_", value).strip("_")
    return value or "feature"




_ACTION_HINT = re.compile(r"(нажим|нажат|клик|открыва|открыти|выбира|показ|отображ|экран|кнопк|чекбокс|разметить|отправ)", re.IGNORECASE)
_BULLET = re.compile(r"^\s*[-•–—*·]\s+")
_PAGE_MARKER = re.compile(r"^\[(Страница|Таблица) \d+\]$")
_EXPLICIT_NUMBER = re.compile(r"^\s*(?:п\.?\s*)?(\d+(?:\.\d+)*)[.)]?\s+(.+)$", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[«\"(]?[А-ЯЁA-Z0-9])")


def split_requirements(text: str) -> list[Requirement]:
    """Делит БТ на пункты.

    Если строки документа пронумерованы («1.», «2.1)»), сохраняются номера автора.
    Иначе каждое предложение получает сквозной номер, чтобы вопросы и риски могли
    ссылаться на конкретный пункт.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip() and not _PAGE_MARKER.match(line.strip())]
    numbered = [_EXPLICIT_NUMBER.match(line) for line in lines]
    real_items = [m for m in numbered if m and not _looks_like_heading(m.group(2))]
    if lines and len(real_items) >= 2:
        items: list[Requirement] = []
        section = ""
        for line, match in zip(lines, numbered):
            if match and _looks_like_heading(match.group(2)):
                section = match.group(2).strip()
            elif match:
                items.append(Requirement(match.group(1), match.group(2).strip(), section))
            elif items:
                joiner = "\n" if _BULLET.match(line) or items[-1].text.rstrip().endswith(":") else " "
                items[-1].text += joiner + line
        return items
    # Склеиваем строки, разорванные переносом в PDF: продолжение начинается со строчной буквы.
    paragraphs: list[str] = []
    for line in lines:
        if paragraphs and not paragraphs[-1].rstrip().endswith((".", "!", "?", "…", ":", ";")) and line[:1].islower():
            paragraphs[-1] += " " + line
        else:
            paragraphs.append(line)
    sentences: list[str] = []
    for line in paragraphs:
        if _BULLET.match(line) and sentences:
            sentences[-1] += "\n" + line
            continue
        sentences.extend(part.strip() for part in _SENTENCE_SPLIT.split(line) if part.strip())
    return [Requirement(str(index), sentence) for index, sentence in enumerate(sentences, 1)]


def numbered_requirements_text(items: list[Requirement]) -> str:
    lines = []
    for item in items:
        body = item.text.replace("\n", "\n    ")
        extra = " (к пункту приложен скриншот)" if item.has_image else ""
        lines.append(f"[п. {item.id}] {body}{extra}")
    return "\n".join(lines)
