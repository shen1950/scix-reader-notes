#!/usr/bin/env python3
"""Export Bohrium desktop reader highlights, notes and reading progress to Markdown.

Standard-library only. The source SQLite database is always opened read-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote

EXIT_OK = 0
EXIT_SOURCE = 2
EXIT_EMPTY = 3

REQUIRED_LIBRARY_COLUMNS = ("kind", "scope", "key", "payload")
ANNOTATION_KINDS = {
    "annotation",
    "annotations",
    "highlight",
    "highlights",
    "note",
    "notes",
    "markup",
    "markups",
    "reader_annotation",
    "reader_annotations",
    "reader_highlight",
    "reader_highlights",
    "reader_note",
    "reader_notes",
    "pdf_annotation",
    "pdf_annotations",
    "margin_note",
    "margin_notes",
    "comment",
    "comments",
}
IGNORED_LIBRARY_KINDS = {"account", "binding", "document"}
ANNOTATION_TABLE_RE = re.compile(
    r"(?:annot|highlight|note|comment|markup|reader_marks?|^marks?$)", re.IGNORECASE
)

COLOR_NAMES = {
    "yellow": ("黄色", "#ffd400"),
    "黄": ("黄色", "#ffd400"),
    "green": ("绿色", "#b8e986"),
    "绿": ("绿色", "#b8e986"),
    "blue": ("蓝色", "#a8d8ff"),
    "蓝": ("蓝色", "#a8d8ff"),
    "red": ("红色", "#ffb3ba"),
    "红": ("红色", "#ffb3ba"),
    "pink": ("粉色", "#ffc0cb"),
    "rose": ("粉色", "#ffc0cb"),
    "粉": ("粉色", "#ffc0cb"),
    "purple": ("紫色", "#d8b4fe"),
    "violet": ("紫色", "#d8b4fe"),
    "紫": ("紫色", "#d8b4fe"),
    "orange": ("橙色", "#ffc078"),
    "橙": ("橙色", "#ffc078"),
    "gray": ("灰色", "#d9d9d9"),
    "grey": ("灰色", "#d9d9d9"),
    "灰": ("灰色", "#d9d9d9"),
}
COLOR_HEX_NAMES = {
    "#ffd400": ("黄色", "#ffd400"),
    "#ffff00": ("黄色", "#ffd400"),
    "#ffeb3b": ("黄色", "#ffd400"),
    "#fdd835": ("黄色", "#ffd400"),
    "#b8e986": ("绿色", "#b8e986"),
    "#00ff00": ("绿色", "#b8e986"),
    "#4caf50": ("绿色", "#b8e986"),
    "#a8d8ff": ("蓝色", "#a8d8ff"),
    "#0000ff": ("蓝色", "#a8d8ff"),
    "#2196f3": ("蓝色", "#a8d8ff"),
    "#ffb3ba": ("红色", "#ffb3ba"),
    "#ff0000": ("红色", "#ffb3ba"),
    "#f44336": ("红色", "#ffb3ba"),
    "#ffc0cb": ("粉色", "#ffc0cb"),
    "#d8b4fe": ("紫色", "#d8b4fe"),
    "#9c27b0": ("紫色", "#d8b4fe"),
    "#ffc078": ("橙色", "#ffc078"),
    "#ff9800": ("橙色", "#ffc078"),
    "#d9d9d9": ("灰色", "#d9d9d9"),
    "#9e9e9e": ("灰色", "#d9d9d9"),
}
TYPE_LABELS = {
    "highlight": "高亮",
    "underline": "下划线",
    "strike": "删除线",
    "strikethrough": "删除线",
    "note": "笔记",
    "comment": "批注",
    "text": "文本批注",
    "ink": "手写",
    "draw": "手绘",
    "area": "区域批注",
}


def norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def parse_json_object(raw: Any) -> Tuple[Optional[Any], Optional[str]]:
    if raw is None:
        return None, "empty"
    if isinstance(raw, (dict, list)):
        return raw, None
    try:
        return json.loads(str(raw)), None
    except Exception as exc:
        return None, str(exc)


def first_value(mapping: Dict[str, Any], keys: Sequence[str]) -> Any:
    if not isinstance(mapping, dict):
        return None
    lookup = {norm_key(k): v for k, v in mapping.items()}
    for key in keys:
        nk = norm_key(key)
        if nk in lookup:
            value = lookup[nk]
            if value not in (None, "", [], {}):
                return value
    return None


def to_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, dict):
        for key in ("page", "pageNumber", "pageIndex", "pageNo", "value", "index"):
            if key in value:
                return to_int(value[key])
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        match = re.search(r"-?\d+", text)
        if match:
            return int(match.group(0))
    return None


def to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value.strip())
        if match:
            return float(match.group(0))
    return None


def parse_time(value: Any) -> Optional[datetime]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        for key in ("iso", "value", "date", "$date", "time", "timestamp"):
            if key in value:
                parsed = parse_time(value[key])
                if parsed is not None:
                    return parsed
        seconds = value.get("seconds", value.get("_seconds"))
        millis = value.get("milliseconds", value.get("_milliseconds"))
        if isinstance(seconds, (int, float)):
            return datetime.fromtimestamp(float(seconds), tz=timezone.utc)
        if isinstance(millis, (int, float)):
            return datetime.fromtimestamp(float(millis) / 1000.0, tz=timezone.utc)
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:
            number /= 1000.0
        elif number > 1e10:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
            return parse_time(float(text))
        candidate = text.replace("Z", "+00:00").replace("z", "+00:00")
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


def fmt_time(value: Optional[datetime]) -> str:
    if value is None:
        return "未知"
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def clean_inline(text: Any) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def stringify_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("content", "text", "value", "body", "note", "comment"):
            if key in value:
                nested = stringify_text(value[key])
                if nested:
                    return nested
        return ""
    if isinstance(value, list):
        parts = [stringify_text(v) for v in value]
        return "\n".join(p for p in parts if p)
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


COLOR_LABEL_HEX = {
    label: COLOR_HEX_NAMES.get(COLOR_NAMES.get(name, ("", ""))[1], ("", "#ffd400"))[1]
    for name, (label, _hex) in COLOR_NAMES.items()
}
COLOR_LABEL_HEX.update(
    {
        "黄色": "#ffd400",
        "绿色": "#b8e986",
        "蓝色": "#a8d8ff",
        "红色": "#ffb3ba",
        "粉色": "#ffc0cb",
        "紫色": "#d8b4fe",
        "橙色": "#ffc078",
        "灰色": "#d9d9d9",
    }
)


def describe_color(raw: Any) -> str:
    if raw is None or raw == "":
        return "未标注颜色"
    if isinstance(raw, dict):
        name = first_value(raw, ("name", "label", "colorName", "color_name", "color", "colour", "value", "hex"))
        hex_value = first_value(raw, ("hex", "color", "colour", "value"))
        parts = []
        if name is not None:
            parts.append(str(name))
        if hex_value is not None and str(hex_value) != str(name):
            parts.append(str(hex_value))
        if not parts:
            return "未标注颜色"
        return describe_color(" / ".join(parts))
    text = clean_inline(raw)
    if not text:
        return "未标注颜色"
    tokens = [t.strip() for t in re.split(r"[/,，;；\s]+", text) if t.strip()]
    label = ""
    explicit_hex = ""
    for token in tokens:
        lower = token.lower()
        hex_match = re.search(r"#[0-9a-fA-F]{3,8}", token)
        if hex_match:
            explicit_hex = hex_match.group(0).lower()
        if lower in COLOR_NAMES:
            label = label or COLOR_NAMES[lower][0]
            explicit_hex = explicit_hex or COLOR_NAMES[lower][1]
        elif explicit_hex in COLOR_HEX_NAMES:
            label = label or COLOR_HEX_NAMES[explicit_hex][0]
        elif token in COLOR_LABEL_HEX:
            label = label or token
        elif lower in COLOR_LABEL_HEX:
            label = label or token
    if label:
        return f"{label}（{explicit_hex}）" if explicit_hex else label
    return text


def format_progress(doc: "Document") -> str:
    percent = doc.progress_percent
    if percent is None and doc.current_page is not None and doc.page_count:
        percent = max(0.0, min(100.0, doc.current_page / doc.page_count * 100.0))
    percent_text = ""
    if percent is not None:
        rounded = round(float(percent), 1)
        percent_text = f"{rounded:g}%"
    page_text = ""
    if doc.current_page is not None and doc.page_count:
        page_text = f"第 {doc.current_page} / {doc.page_count} 页"
    elif doc.current_page is not None:
        page_text = f"第 {doc.current_page} 页"
    elif doc.page_count:
        page_text = f"共 {doc.page_count} 页"
    if percent_text and page_text:
        return f"{percent_text}（{page_text}）"
    if percent_text:
        return percent_text
    if page_text:
        return f"进度未知（{page_text}）"
    return "未知"


def normalize_authors(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        pieces = [p.strip() for p in re.split(r"[;；,，、\n]+", value)]
        return [p for p in pieces if p]
    if isinstance(value, dict):
        for key in ("name", "literal", "displayName", "author"):
            if key in value:
                nested = normalize_authors(value[key])
                if nested:
                    return nested
        return []
    if isinstance(value, list):
        out: List[str] = []
        for item in value:
            out.extend(normalize_authors(item))
        return out
    return [str(value)]


def stable_hash(*parts: Any) -> str:
    h = hashlib.sha1()
    for part in parts:
        h.update(str(part).encode("utf-8", "ignore"))
        h.update(b"\x1f")
    return h.hexdigest()


def derive_doc_id(explicit: Any, fallback_parts: Sequence[Any]) -> str:
    if explicit not in (None, ""):
        text = clean_inline(explicit)
        if text:
            return text
    return "doc-" + stable_hash(*fallback_parts)[:16]


def looks_like_id(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    return bool(re.fullmatch(r"[0-9a-fA-F]{16,64}", text.strip()))


@dataclass
class Annotation:
    doc_id: str
    page: Optional[int]
    color: str
    text: str
    note: str
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    ann_id: str
    ann_type: str = ""
    position: str = ""

    @property
    def when(self) -> Optional[datetime]:
        return self.updated_at or self.created_at

    def dedupe_key(self) -> Tuple[Any, ...]:
        return (
            self.doc_id,
            self.page,
            self.color,
            self.text,
            self.note,
            self.created_at.isoformat() if self.created_at else None,
        )


@dataclass
class Document:
    doc_id: str
    title: str = ""
    authors: List[str] = field(default_factory=list)
    file_name: str = ""
    file_path: str = ""
    journal: str = ""
    year: str = ""
    page_count: Optional[int] = None
    current_page: Optional[int] = None
    progress_percent: Optional[float] = None
    last_read_at: Optional[datetime] = None
    added_at: Optional[datetime] = None
    annotations: List[Annotation] = field(default_factory=list)
    source_kinds: set = field(default_factory=set)

    @property
    def display_title(self) -> str:
        if clean_inline(self.title):
            return clean_inline(self.title)
        if clean_inline(self.file_name):
            return clean_inline(self.file_name)
        if clean_inline(self.file_path):
            return Path(self.file_path).name
        return f"未命名文档（{self.doc_id[:8]}）"

    @property
    def activity_time(self) -> Optional[datetime]:
        times = [t for t in [self.last_read_at, self.added_at] if t is not None]
        times.extend(a.when for a in self.annotations if a.when is not None)
        return max(times) if times else None


class Collector:
    def __init__(self) -> None:
        self.docs: Dict[str, Document] = {}
        self.warnings: List[str] = []
        self.skipped_rows = 0
        self.invalid_json_rows = 0
        self.sources: List[Dict[str, str]] = []
        self._warned: set = set()

    def warn(self, message: str) -> None:
        if message not in self._warned:
            self._warned.add(message)
            self.warnings.append(message)

    def get_doc(self, doc_id: str) -> Document:
        doc = self.docs.get(doc_id)
        if doc is None:
            doc = Document(doc_id=doc_id)
            self.docs[doc_id] = doc
        return doc

    def resolve_doc_for_annotation(
        self,
        explicit_id: Any,
        title_hint: Optional[str] = None,
        file_hint: Optional[str] = None,
    ) -> str:
        raw = clean_inline(explicit_id)
        if raw and raw in self.docs:
            return raw
        if raw:
            for doc in self.docs.values():
                if doc.doc_id.lower() == raw.lower() or doc.file_name.lower() == raw.lower():
                    return doc.doc_id
        if title_hint:
            for doc in self.docs.values():
                if doc.display_title.lower() == clean_inline(title_hint).lower():
                    return doc.doc_id
        if file_hint:
            hint = clean_inline(file_hint).lower()
            for doc in self.docs.values():
                if doc.file_name.lower() == hint or doc.file_path.lower().endswith(hint):
                    return doc.doc_id
        if not raw and len(self.docs) == 1:
            only = next(iter(self.docs.values()))
            return only.doc_id
        doc_id = raw if raw else "doc-" + stable_hash(title_hint or file_hint or "annotations")[:16]
        doc = self.get_doc(doc_id)
        if not doc.title and title_hint:
            doc.title = clean_inline(title_hint)
        if not doc.file_name and file_hint:
            doc.file_name = clean_inline(file_hint)
        return doc_id

    def add_annotation(self, doc_id: str, mapping: Dict[str, Any], source: str) -> Optional[Annotation]:
        if not isinstance(mapping, dict):
            self.skipped_rows += 1
            return None

        page_raw = first_value(
            mapping,
            ["page", "page_number", "pageNumber", "page_no", "pageNo", "page_index", "pageIndex", "pdfPage", "pagenum"],
        )
        position_raw = first_value(mapping, ["position", "rects", "rect", "bounds", "location", "anchor"])
        if page_raw is None and isinstance(position_raw, dict):
            page_raw = first_value(position_raw, ["page", "pageNumber", "pageIndex"])
        page = to_int(page_raw)
        if page is not None and page < 0:
            page = None

        text_raw = first_value(
            mapping,
            ["selectedText", "selected_text", "highlightedText", "highlighted_text", "quote", "selection", "snippet", "text"],
        )
        note_raw = first_value(
            mapping,
            ["note", "notes", "comment", "remark", "memo", "annotationText", "annotation_text", "body"],
        )
        content_raw = first_value(mapping, ["content"])
        if text_raw is None and content_raw is not None and note_raw is not None:
            text_raw = content_raw
        elif note_raw is None and content_raw is not None and text_raw is not None:
            note_raw = content_raw
        elif text_raw is None and content_raw is not None and note_raw is None:
            text_raw = content_raw

        text = stringify_text(text_raw)
        note = stringify_text(note_raw)
        if not text and not note:
            self.skipped_rows += 1
            return None

        color_raw = first_value(
            mapping,
            ["color", "colour", "highlightColor", "highlight_color", "colorName", "color_name", "style"],
        )
        color = describe_color(color_raw)

        created = parse_time(
            first_value(mapping, ["createdAt", "created_at", "created", "createTime", "create_time", "ctime", "timestamp", "time", "date", "addedAt"])
        )
        updated = parse_time(
            first_value(mapping, ["updatedAt", "updated_at", "updated", "updateTime", "update_time", "mtime", "modifiedAt", "modified_at"])
        )
        if created is None:
            created = updated

        type_raw = first_value(mapping, ["type", "annotationType", "annotation_type", "kind"])
        type_text = clean_inline(type_raw).lower()
        ann_type = TYPE_LABELS.get(type_text, clean_inline(type_raw))

        ann_id_raw = first_value(mapping, ["annotationId", "annotation_id", "highlightId", "highlight_id", "noteId", "note_id", "id", "uuid", "key"])
        ann_id = clean_inline(ann_id_raw)
        if not ann_id:
            ann_id = "ann-" + stable_hash(doc_id, page, color, text, note, created.isoformat() if created else "")[:12]

        position = ""
        if position_raw is not None:
            if isinstance(position_raw, (dict, list)):
                position = json.dumps(position_raw, ensure_ascii=False, sort_keys=True)
            else:
                position = clean_inline(position_raw)
            if len(position) > 240:
                position = position[:237] + "..."

        return Annotation(
            doc_id=doc_id,
            page=page,
            color=color,
            text=text,
            note=note,
            created_at=created,
            updated_at=updated,
            ann_id=ann_id,
            ann_type=ann_type,
            position=position,
        )


def connect_readonly(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    uri_path = quote(str(resolved).replace("\\", "/"), safe="/:")
    con = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def list_tables(con: sqlite3.Connection) -> Dict[str, str]:
    rows = con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
    return {str(row[0]).lower(): str(row[0]) for row in rows if not str(row[0]).startswith("sqlite_")}


def table_columns(con: sqlite3.Connection, table: str) -> List[str]:
    return [str(row[1]) for row in con.execute(f'PRAGMA table_info("{table}")').fetchall()]


def col_lookup(columns: Sequence[str]) -> Dict[str, str]:
    return {norm_key(c): c for c in columns}


def pick_column(cols: Dict[str, str], names: Sequence[str]) -> Optional[str]:
    for name in names:
        found = cols.get(norm_key(name))
        if found:
            return found
    return None


def parse_document_payload(payload: Dict[str, Any], key: str, collector: Collector) -> Document:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    progress = payload.get("progress") if isinstance(payload.get("progress"), dict) else {}

    explicit_id = first_value(payload, ["documentHash", "document_hash", "hash", "localFileId", "local_file_id", "documentId", "document_id", "id"])
    if explicit_id is None:
        explicit_id = first_value(metadata, ["documentHash", "hash", "id"])
    file_name = clean_inline(first_value(payload, ["fileName", "file_name", "filename"]) or first_value(metadata, ["fileName", "filename"]))
    file_path = clean_inline(first_value(payload, ["absolutePath", "absolute_path", "filePath", "path", "file_path"]))
    title = clean_inline(
        first_value(payload, ["displayTitle", "display_title", "title"])
        or first_value(metadata, ["displayTitle", "title", "fileName"])
        or file_name
        or (Path(file_path).name if file_path else "")
    )
    if not file_name and file_path:
        file_name = Path(file_path).name

    doc_id = derive_doc_id(explicit_id, [key, file_path, file_name, title])
    doc = collector.get_doc(doc_id)
    if title and not doc.title:
        doc.title = title
    authors = normalize_authors(first_value(payload, ["authors", "author"]) or first_value(metadata, ["authors", "author"]))
    if authors and not doc.authors:
        doc.authors = authors
    if file_name and not doc.file_name:
        doc.file_name = file_name
    if file_path and not doc.file_path:
        doc.file_path = file_path
    journal = clean_inline(first_value(payload, ["journal", "venue", "containerTitle"]) or first_value(metadata, ["journal"]))
    if journal and not doc.journal:
        doc.journal = journal
    published = clean_inline(first_value(payload, ["publishedDate", "published_date", "year", "date"]) or first_value(metadata, ["publishedDate", "year"]))
    if published and not doc.year:
        match = re.search(r"\d{4}", published)
        doc.year = match.group(0) if match else published[:16]

    page_count = to_int(first_value(payload, ["pageCount", "page_count", "pages", "totalPages"]) or first_value(progress, ["pageCount", "page_count"]) or first_value(metadata, ["pageCount"]))
    if page_count is not None and page_count > 0:
        doc.page_count = page_count

    resume_page = to_int(first_value(payload, ["resumePage", "resume_page", "currentPage", "current_page"]) or first_value(progress, ["resumePage", "currentPage"]))
    last_page = to_int(first_value(payload, ["lastPage", "last_page", "furthestPage", "furthest_page"]) or first_value(progress, ["lastPage", "furthestPage"]))
    current_page = resume_page if resume_page is not None and resume_page > 0 else last_page
    if current_page is not None and current_page >= 0:
        doc.current_page = current_page

    percent = to_float(first_value(payload, ["progressPercent", "progress_percent", "percent", "readingPercent"]) or first_value(progress, ["percent", "progressPercent"]))
    if percent is not None:
        if 0 <= percent <= 1 and first_value(payload, ["progressPercent", "percent"]) is not None and "." in str(percent):
            percent *= 100.0
        doc.progress_percent = max(0.0, min(100.0, percent))
    elif doc.current_page is not None and doc.page_count:
        doc.progress_percent = max(0.0, min(100.0, doc.current_page / doc.page_count * 100.0))

    last_read = parse_time(
        first_value(payload, ["lastReadAt", "last_read_at", "lastOpenedAt", "last_opened_at", "updatedAt"])
        or first_value(progress, ["lastReadAt", "updatedAt"])
    )
    added = parse_time(first_value(payload, ["addedAt", "added_at", "createdAt", "created_at"]))
    if last_read is not None:
        doc.last_read_at = last_read
    if added is not None:
        doc.added_at = added
    doc.source_kinds.add("reader-library")
    return doc


def parse_annotation_payload_items(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("annotations", "highlights", "items", "notes", "marks"):
        nested = payload.get(key)
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
    return [payload]


def annotation_doc_id_from_payload(payload: Dict[str, Any]) -> Any:
    nested_doc = payload.get("document") if isinstance(payload.get("document"), dict) else {}
    return (
        first_value(payload, ["documentHash", "document_hash", "docHash", "doc_hash", "fileHash", "file_hash", "localFileId", "local_file_id", "documentId", "document_id", "docId", "doc_id"])
        or first_value(nested_doc, ["documentHash", "hash", "localFileId", "documentId", "id"])
    )


def read_library_rows(con: sqlite3.Connection, collector: Collector) -> bool:
    tables = list_tables(con)
    actual = tables.get("library_rows")
    if not actual:
        return False
    cols = table_columns(con, actual)
    cols_norm = {norm_key(c) for c in cols}
    missing = [c for c in REQUIRED_LIBRARY_COLUMNS if norm_key(c) not in cols_norm]
    if missing:
        collector.warn(f"表 {actual} 缺少列：{', '.join(missing)}，已跳过该表。")
        return True

    rows = con.execute(f'SELECT kind, scope, key, payload FROM "{actual}"').fetchall()
    collector.sources.append({"kind": "reader-library", "table": actual})
    for row in rows:
        kind = clean_inline(row["kind"]).lower()
        key = clean_inline(row["key"])
        raw_payload = row["payload"]
        if kind == "document":
            payload, error = parse_json_object(raw_payload)
            if error or not isinstance(payload, dict):
                collector.invalid_json_rows += 1
                collector.warn(f"library_rows 中 kind=document 的 payload 不是有效 JSON 对象（行已跳过）。")
                continue
            parse_document_payload(payload, key, collector)
        elif kind in ANNOTATION_KINDS:
            payload, error = parse_json_object(raw_payload)
            if error:
                collector.invalid_json_rows += 1
                collector.warn(f"library_rows 中 kind={kind} 的 payload 不是有效 JSON（行已跳过）。")
                continue
            items = parse_annotation_payload_items(payload)
            if not items:
                collector.skipped_rows += 1
                continue
            for item in items:
                doc_id_raw = annotation_doc_id_from_payload(item)
                doc_title = first_value(item, ["documentTitle", "document_title", "bookTitle", "book_title", "paperTitle"])
                doc_file = first_value(item, ["fileName", "file_name", "filename"])
                doc_id = collector.resolve_doc_for_annotation(doc_id_raw, clean_inline(doc_title) or None, clean_inline(doc_file) or None)
                ann = collector.add_annotation(doc_id, item, "library_rows")
                if ann:
                    collector.get_doc(doc_id).annotations.append(ann)
                    collector.get_doc(doc_id).source_kinds.add("reader-library-annotations")
        elif kind in IGNORED_LIBRARY_KINDS:
            continue
        else:
            continue
    return True


def read_reader_v3(con: sqlite3.Connection, collector: Collector) -> bool:
    tables = list_tables(con)
    if "reader_documents" not in tables and "reader_files" not in tables and "reader_roots" not in tables:
        return False

    docs_actual = tables.get("reader_documents")
    files_actual = tables.get("reader_files")
    roots_actual = tables.get("reader_roots")

    doc_meta: Dict[str, Dict[str, Any]] = {}
    if docs_actual:
        dcols = table_columns(con, docs_actual)
        dcol = col_lookup(dcols)
        hash_c = pick_column(dcol, ["hash", "document_hash", "id"]) or dcols[0]
        title_c = pick_column(dcol, ["title"])
        status_c = pick_column(dcol, ["parse_status"])
        select = [f'"{hash_c}" AS doc_hash']
        select.append(f'"{title_c}" AS title' if title_c else "NULL AS title")
        select.append(f'"{status_c}" AS parse_status' if status_c else "NULL AS parse_status")
        for row in con.execute(f'SELECT {", ".join(select)} FROM "{docs_actual}"').fetchall():
            doc_hash = clean_inline(row["doc_hash"])
            if not doc_hash:
                collector.skipped_rows += 1
                continue
            doc_meta[doc_hash] = {"title": row["title"], "parse_status": row["parse_status"]}

    file_rows: List[sqlite3.Row] = []
    if files_actual:
        fcols = table_columns(con, files_actual)
        fcol = col_lookup(fcols)
        f_hash = pick_column(fcol, ["hash", "document_hash", "doc_hash", "document_id"])
        f_rel = pick_column(fcol, ["relative_path", "relativePath", "path", "file_path"])
        f_root = pick_column(fcol, ["root_id", "rootId"])
        if not f_hash or not f_rel:
            collector.warn(f"表 {files_actual} 缺少文档哈希或相对路径列，已跳过文件路径补全。")
        elif roots_actual and f_root:
            rcols = table_columns(con, roots_actual)
            rcol = col_lookup(rcols)
            r_id = pick_column(rcol, ["root_id", "rootId", "id"])
            r_display = pick_column(rcol, ["display_path", "displayPath", "native_locator", "path"])
            if r_id and r_display:
                sql = (
                    f'SELECT f."{f_hash}" AS doc_hash, f."{f_rel}" AS rel_path, r."{r_display}" AS root_path '
                    f'FROM "{files_actual}" f LEFT JOIN "{roots_actual}" r ON r."{r_id}" = f."{f_root}" '
                    f'ORDER BY f."{f_rel}"'
                )
                file_rows = con.execute(sql).fetchall()
            else:
                file_rows = con.execute(f'SELECT "{f_hash}" AS doc_hash, "{f_rel}" AS rel_path, NULL AS root_path FROM "{files_actual}" ORDER BY "{f_rel}"').fetchall()
        else:
            file_rows = con.execute(f'SELECT "{f_hash}" AS doc_hash, "{f_rel}" AS rel_path, NULL AS root_path FROM "{files_actual}" ORDER BY "{f_rel}"').fetchall()

    joined = {doc_id: {"kinds": set(), "annotation_count": 0} for doc_id in doc_meta}
    for doc_hash, meta in doc_meta.items():
        doc = collector.get_doc(doc_hash)
        if not doc.title:
            doc.title = clean_inline(meta.get("title"))
        doc.source_kinds.add("reader-v3")

    for row in file_rows:
        doc_hash = clean_inline(row["doc_hash"])
        if not doc_hash:
            collector.skipped_rows += 1
            continue
        rel_path = clean_inline(row["rel_path"])
        root_path = clean_inline(row["root_path"]) if row["root_path"] is not None else ""
        doc = collector.get_doc(doc_hash)
        if not doc.file_name and rel_path:
            doc.file_name = Path(rel_path).name
        if not doc.file_path:
            doc.file_path = os.path.join(root_path, rel_path) if root_path and not os.path.isabs(rel_path) else rel_path
        if not doc.title and rel_path:
            doc.title = Path(rel_path).stem
        doc.source_kinds.add("reader-v3")

    if not docs_actual and not file_rows:
        return True
    collector.sources.append({"kind": "reader-v3", "table": docs_actual or files_actual or ""})
    return True


def read_annotation_tables(con: sqlite3.Connection, collector: Collector, handled_tables: Iterable[str]) -> None:
    tables = list_tables(con)
    handled = {t.lower() for t in handled_tables}
    for lower_name, actual in sorted(tables.items()):
        if lower_name in handled:
            continue
        if not ANNOTATION_TABLE_RE.search(lower_name):
            continue
        if lower_name in {"reader_documents", "reader_files", "reader_roots", "reader_workspaces", "reader_resource_handles", "reader_parse_tasks", "reader_pdf_translation_tasks", "library_rows"}:
            continue

        cols = table_columns(con, actual)
        colmap = col_lookup(cols)
        doc_col = pick_column(
            colmap,
            ["document_hash", "doc_hash", "hash", "document_id", "doc_id", "file_hash", "file_id", "local_file_id", "localFileId", "documentId", "docId"],
        )
        page_col = pick_column(colmap, ["page", "page_number", "pageNumber", "page_no", "pageNo", "page_index", "pageIndex", "pdf_page", "pagenum"])
        color_col = pick_column(colmap, ["color", "colour", "highlight_color", "highlightColor", "color_name", "colorName", "style"])
        text_col = pick_column(colmap, ["selected_text", "selectedText", "highlighted_text", "highlightedText", "quote", "selection", "snippet", "text"])
        note_col = pick_column(colmap, ["note", "notes", "comment", "remark", "memo", "annotation_text", "annotationText", "body"])
        content_col = pick_column(colmap, ["content"])
        if text_col is None and content_col and note_col:
            text_col = content_col
        elif note_col is None and content_col and text_col:
            note_col = content_col
        elif text_col is None and content_col and note_col is None:
            text_col = content_col
        created_col = pick_column(colmap, ["created_at", "createdAt", "created", "create_time", "createTime", "ctime", "timestamp", "time", "date", "added_at"])
        updated_col = pick_column(colmap, ["updated_at", "updatedAt", "updated", "update_time", "updateTime", "mtime", "modified_at", "modifiedAt"])
        id_col = pick_column(colmap, ["annotation_id", "annotationId", "highlight_id", "highlightId", "note_id", "noteId", "id", "uuid", "key"])
        type_col = pick_column(colmap, ["type", "annotation_type", "annotationType", "kind"])
        pos_col = pick_column(colmap, ["position", "rects", "rect", "bounds", "location", "anchor"])
        title_col = pick_column(colmap, ["document_title", "documentTitle", "doc_title", "book_title", "paper_title"])
        file_col = pick_column(colmap, ["file_name", "fileName", "filename"])

        if not any([page_col, color_col, text_col, note_col]):
            collector.warn(f"表 {actual} 缺少页码/颜色/文字/备注列，已跳过。")
            continue
        if not doc_col:
            collector.warn(f"表 {actual} 缺少文档标识列，批注将按页归入未归属文档。")

        select_cols = [c for c in [doc_col, page_col, color_col, text_col, note_col, created_col, updated_col, id_col, type_col, pos_col, title_col, file_col] if c]
        sql = f'SELECT {", ".join(chr(34) + c + chr(34) for c in select_cols)} FROM "{actual}"'
        try:
            rows = con.execute(sql).fetchall()
        except sqlite3.DatabaseError as exc:
            collector.warn(f"读取表 {actual} 失败：{exc}")
            continue
        collector.sources.append({"kind": "annotation-table", "table": actual})

        for row in rows:
            item: Dict[str, Any] = {
                "page": row[page_col] if page_col else None,
                "color": row[color_col] if color_col else None,
                "text": row[text_col] if text_col else None,
                "note": row[note_col] if note_col else None,
                "created_at": row[created_col] if created_col else None,
                "updated_at": row[updated_col] if updated_col else None,
                "id": row[id_col] if id_col else None,
                "type": row[type_col] if type_col else None,
                "position": row[pos_col] if pos_col else None,
            }
            doc_raw = row[doc_col] if doc_col else None
            title_hint = row[title_col] if title_col and row[title_col] is not None else None
            file_hint = row[file_col] if file_col and row[file_col] is not None else None
            doc_id = collector.resolve_doc_for_annotation(doc_raw, title_hint, file_hint)
            ann = collector.add_annotation(doc_id, item, actual)
            if ann:
                collector.get_doc(doc_id).annotations.append(ann)
                collector.get_doc(doc_id).source_kinds.add("annotation-table")


def process_database(path: Path, collector: Collector) -> Tuple[bool, Optional[str]]:
    if not path.exists() or not path.is_file():
        return False, f"数据库文件不存在：{path}"
    try:
        con = connect_readonly(path)
    except (sqlite3.Error, OSError) as exc:
        return False, f"无法只读打开数据库 {path}：{exc}"
    try:
        tables = list_tables(con)
        if not tables:
            return False, f"数据库为空或没有数据表：{path}"
        handled = set()
        if "library_rows" in tables:
            read_library_rows(con, collector)
            handled.add("library_rows")
        if any(t in tables for t in ("reader_documents", "reader_files", "reader_roots")):
            read_reader_v3(con, collector)
            handled.update(t for t in ("reader_documents", "reader_files", "reader_roots", "reader_workspaces", "reader_resource_handles", "reader_parse_tasks", "reader_pdf_translation_tasks") if t in tables)
        # Explicit annotation tables can exist alongside either schema.
        read_annotation_tables(con, collector, handled)
        if not handled and not any(ANNOTATION_TABLE_RE.search(t) for t in tables):
            return False, f"未识别到玻尔阅读器数据表：{path}（表：{', '.join(sorted(tables))}）"
    except sqlite3.DatabaseError as exc:
        return False, f"数据库损坏或不是有效的 SQLite 文件 {path}：{exc}"
    finally:
        con.close()
    return True, None


def discover_databases() -> List[Path]:
    home = Path.home()
    candidates: List[Path] = [
        home / ".bohrium" / "desktop" / "prod" / "reader-v3" / "reader.sqlite3",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "com.bohrium.scix" / "reader-library.sqlite3")
    candidates.extend(
        [
            home / ".config" / "com.bohrium.scix" / "reader-library.sqlite3",
            home / "Library" / "Application Support" / "com.bohrium.scix" / "reader-library.sqlite3",
        ]
    )
    found: List[Path] = []
    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve()).lower()
        except OSError:
            key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        if candidate.exists() and candidate.is_file():
            found.append(candidate)
    return found


def dedupe_annotations(doc: Document) -> None:
    seen = set()
    unique: List[Annotation] = []
    for ann in doc.annotations:
        key = ann.dedupe_key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(ann)
    unique.sort(
        key=lambda a: (
            a.page is None,
            a.page if a.page is not None else 0,
            a.created_at is None,
            a.created_at or datetime.max.replace(tzinfo=timezone.utc),
            a.ann_id,
        )
    )
    doc.annotations = unique


def parse_since(raw: str) -> datetime:
    parsed = parse_time(raw)
    if parsed is None:
        raise argparse.ArgumentTypeError(f"无法解析日期/时间：{raw}（示例：2026-01-01 或 2026-01-01T12:00:00Z）")
    return parsed


def filter_documents(
    docs: List[Document],
    since: Optional[datetime],
    doc_filters: Optional[Sequence[str]],
    limit: Optional[int],
) -> List[Document]:
    result: List[Document] = []
    for doc in docs:
        if doc_filters:
            haystack = " ".join(
                [doc.doc_id, doc.title, doc.display_title, doc.file_name, doc.file_path, " ".join(doc.authors)]
            ).lower()
            if not any(token.lower() in haystack for token in doc_filters):
                continue
        if since is not None:
            kept = []
            for ann in doc.annotations:
                when = ann.when
                if when is not None and when >= since:
                    kept.append(ann)
            doc.annotations = kept
            doc_time = doc.last_read_at or doc.added_at
            if not kept and not (doc_time is not None and doc_time >= since):
                continue
        result.append(doc)

    def sort_key(doc: Document) -> Tuple[float, str]:
        activity = doc.activity_time
        ts = activity.timestamp() if activity is not None else 0.0
        return (-ts, doc.display_title.lower())

    result.sort(key=sort_key)
    if limit is not None:
        result = result[:limit]
    return result


def sanitize_filename(title: str, fallback: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title or "")
    cleaned = re.sub(r"\s+", "-", cleaned.strip())
    cleaned = cleaned.strip(".-_")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > 48:
        cleaned = cleaned[:48].rstrip(".-_")
    return cleaned


def render_quote(text: str) -> List[str]:
    if not text:
        return ["  > （无）"]
    lines = text.split("\n")
    return [f"  > {line}" if line else "  >" for line in lines]


def render_document_markdown(doc: Document) -> str:
    lines: List[str] = [f"# {clean_inline(doc.display_title)}", ""]
    lines.append(f"- 文档 ID：`{clean_inline(doc.doc_id)}`")
    authors = "、".join(clean_inline(a) for a in doc.authors if clean_inline(a))
    lines.append(f"- 作者：{authors if authors else '未知'}")
    file_label = clean_inline(doc.file_name) or clean_inline(doc.file_path) or "未知"
    lines.append(f"- 文件：{file_label}")
    if doc.file_path and clean_inline(doc.file_path) != file_label:
        lines.append(f"- 路径：{clean_inline(doc.file_path)}")
    meta_bits = [b for b in [clean_inline(doc.journal), clean_inline(doc.year)] if b]
    if meta_bits:
        lines.append(f"- 来源：{' · '.join(meta_bits)}")
    lines.append(f"- 阅读进度：{format_progress(doc)}")
    lines.append(f"- 批注数量：{len(doc.annotations)}")
    lines.append("")

    if not doc.annotations:
        lines.append("## 批注")
        lines.append("")
        lines.append("该文档暂无高亮或批注。")
        lines.append("")
        return "\n".join(lines)

    by_page: Dict[Optional[int], List[Annotation]] = {}
    for ann in doc.annotations:
        by_page.setdefault(ann.page, []).append(ann)
    ordered_pages = sorted(by_page.keys(), key=lambda p: (p is None, p if p is not None else 0))

    lines.append("## 批注")
    lines.append("")
    for page in ordered_pages:
        page_label = f"第 {page} 页" if page is not None else "页码未知"
        lines.append(f"### {page_label}")
        lines.append("")
        for idx, ann in enumerate(by_page[page], 1):
            type_label = ann.ann_type or "高亮"
            lines.append(f"#### 批注 {idx} · {ann.color}")
            lines.append("")
            lines.append(f"- 类型：{type_label}")
            lines.append("- 选中文字：")
            lines.extend(render_quote(ann.text))
            lines.append("- 备注：")
            lines.extend(render_quote(ann.note))
            lines.append(f"- 时间：{fmt_time(ann.created_at)}")
            if ann.updated_at is not None and ann.created_at is not None and ann.updated_at != ann.created_at:
                lines.append(f"- 更新时间：{fmt_time(ann.updated_at)}")
            if ann.position:
                lines.append(f"- 位置：{ann.position}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def md_cell(value: str) -> str:
    return clean_inline(value).replace("|", "\\|") or "—"


def render_index_markdown(docs: List[Document], exported_at: datetime, databases: Sequence[str]) -> str:
    with_annotations = sum(1 for d in docs if d.annotations)
    total_annotations = sum(len(d.annotations) for d in docs)
    lines: List[str] = [
        "# 玻尔阅读器批注导出",
        "",
        f"- 导出时间：{fmt_time(exported_at)}",
        f"- 数据源：{('、'.join(f'`{d}`' for d in databases) if databases else '（未记录）')}",
        f"- 文档数：{len(docs)}",
        f"- 有批注文档数：{with_annotations}",
        f"- 批注总数：{total_annotations}",
        "",
    ]
    if not docs:
        lines.append("未找到可导出的文档或批注。")
        lines.append("")
        return "\n".join(lines)
    lines.extend(
        [
            "| 文档 | 作者 | 阅读进度 | 批注数 | 文件 |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
    for doc, filename in docs_index_pairs(docs):
        link_title = md_cell(doc.display_title).replace("[", "\\[").replace("]", "\\]")
        authors = md_cell("、".join(doc.authors) if doc.authors else "未知")
        progress = md_cell(format_progress(doc))
        file_label = md_cell(doc.file_name or doc.file_path or "—")
        lines.append(
            f"| [{link_title}]({quote(filename, safe='-_.()')}) | {authors} | {progress} | {len(doc.annotations)} | {file_label} |"
        )
    lines.append("")
    return "\n".join(lines)


def doc_output_filename(doc: Document) -> str:
    suffix = stable_hash(doc.doc_id)[:8]
    if re.fullmatch(r"[0-9a-fA-F]{8,}", doc.doc_id):
        suffix = doc.doc_id[:8].lower()
    slug = sanitize_filename(doc.display_title, "document")
    return f"{slug}-{suffix}.md"


def docs_index_pairs(docs: List[Document]) -> List[Tuple[Document, str]]:
    used: Dict[str, int] = {}
    pairs: List[Tuple[Document, str]] = []
    for doc in docs:
        base = doc_output_filename(doc)
        name = base
        if name in used:
            used[name] += 1
            stem = name[:-3]
            name = f"{stem}-{used[name]}.md"
        else:
            used[name] = 0
        pairs.append((doc, name))
    return pairs


def build_summary(
    docs: List[Document],
    databases: Sequence[Path],
    collector: Collector,
    out_dir: Path,
    exit_code: int,
) -> Dict[str, Any]:
    annotations = [a for d in docs for a in d.annotations]
    pages = {(a.doc_id, a.page) for a in annotations if a.page is not None}
    return {
        "ok": exit_code == EXIT_OK,
        "exit_code": exit_code,
        "out_dir": str(out_dir),
        "databases": [str(p) for p in databases],
        "schema_sources": collector.sources,
        "summary": {
            "documents": len(docs),
            "documents_with_annotations": sum(1 for d in docs if d.annotations),
            "annotations": len(annotations),
            "pages_with_annotations": len(pages),
            "skipped_rows": collector.skipped_rows,
            "invalid_json_rows": collector.invalid_json_rows,
        },
        "warnings": collector.warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reader_notes.py",
        description="从玻尔桌面客户端阅读器 SQLite 库导出 PDF 高亮、批注与阅读进度为 Markdown（只读）。",
    )
    parser.add_argument(
        "--db",
        action="append",
        default=None,
        metavar="PATH",
        help="阅读器 SQLite 数据库路径；可重复传入 reader.sqlite3 与 reader-library.sqlite3。省略时自动发现常见路径。",
    )
    parser.add_argument(
        "--out-dir",
        default="scix-reader-notes-out",
        metavar="DIR",
        help="输出目录（默认：./scix-reader-notes-out）。建议指向临时/快照目录，避免把真实笔记提交进版本库。",
    )
    parser.add_argument(
        "--since",
        type=parse_since,
        default=None,
        metavar="DATE",
        help="只保留该时间之后的批注/文档（ISO 日期或时间，例如 2026-01-01 或 2026-01-01T12:00:00Z）。",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="最多导出 N 个文档（按最近阅读/批注时间倒序）。",
    )
    parser.add_argument(
        "--doc",
        action="append",
        default=None,
        metavar="TEXT",
        help="按文档标题、作者、文件名或文档 ID 子串过滤；可重复传入（任一匹配）。",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="向标准输出打印 JSON 统计（不含标题、批注正文等真实内容）。",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    collector = Collector()
    explicit_dbs = list(args.db) if args.db else []
    db_paths: List[Path] = []
    source_errors: List[str] = []

    if explicit_dbs:
        for raw in explicit_dbs:
            path = Path(raw).expanduser()
            if path not in db_paths:
                db_paths.append(path)
    else:
        db_paths = discover_databases()
        if not db_paths:
            message = (
                "未自动发现玻尔阅读器数据库。请用 --db 指定 reader.sqlite3 或 reader-library.sqlite3；"
                "常见路径：~/.bohrium/desktop/prod/reader-v3/reader.sqlite3、%APPDATA%/com.bohrium.scix/reader-library.sqlite3。"
            )
            collector.warn(message)
            if args.json:
                print(json.dumps(build_summary([], [], collector, Path(args.out_dir), EXIT_SOURCE), ensure_ascii=False, indent=2))
            else:
                print(message, file=sys.stderr)
            return EXIT_SOURCE

    usable: List[Path] = []
    for path in db_paths:
        ok, error = process_database(path, collector)
        if ok:
            usable.append(path)
        elif error:
            source_errors.append(error)
            collector.warn(error)

    if not usable:
        message = source_errors[-1] if source_errors else "没有可读取的玻尔阅读器数据库。"
        if args.json:
            print(json.dumps(build_summary([], [], collector, Path(args.out_dir), EXIT_SOURCE), ensure_ascii=False, indent=2))
        else:
            print(message, file=sys.stderr)
        return EXIT_SOURCE

    if not collector.docs and not collector.warnings:
        collector.warn("未发现文档或批注。")

    docs_all = list(collector.docs.values())
    for doc in docs_all:
        dedupe_annotations(doc)

    docs = filter_documents(docs_all, args.since, args.doc, args.limit)
    out_dir = Path(args.out_dir).expanduser()
    exported_at = datetime.now(timezone.utc)

    if not docs:
        collector.warn("筛选后没有可导出的文档或批注（空库、表结构不匹配或过滤条件过严）。")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.md").write_text(render_index_markdown([], exported_at, [str(p) for p in usable]), encoding="utf-8", newline="\n")
        exit_code = EXIT_EMPTY
        if args.json:
            print(json.dumps(build_summary([], usable, collector, out_dir, exit_code), ensure_ascii=False, indent=2))
        else:
            for warning in collector.warnings:
                print(f"提示：{warning}")
            print("未找到可导出的文档或批注，已写入空的 index.md。")
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    pairs = docs_index_pairs(docs)
    for doc, filename in pairs:
        (out_dir / filename).write_text(render_document_markdown(doc), encoding="utf-8", newline="\n")

    total_annotations = sum(len(d.annotations) for d in docs)
    if total_annotations == 0:
        collector.warn("未发现批注记录（数据库可能只保存文档与阅读进度，或该客户端版本未在 SQLite 中保存高亮/批注）。")

    (out_dir / "index.md").write_text(render_index_markdown(docs, exported_at, [str(p) for p in usable]), encoding="utf-8", newline="\n")
    exit_code = EXIT_OK

    if args.json:
        print(json.dumps(build_summary(docs, usable, collector, out_dir, exit_code), ensure_ascii=False, indent=2))
    else:
        for warning in collector.warnings:
            print(f"提示：{warning}")
        with_ann = sum(1 for d in docs if d.annotations)
        print(
            f"已导出 {len(docs)} 个文档（其中有批注 {with_ann} 个），共 {total_annotations} 条批注 -> {out_dir}"
        )
    return exit_code


def ensure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    ensure_utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 0:
        parser.error("--limit 必须是非负整数")
    try:
        return run(args)
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
