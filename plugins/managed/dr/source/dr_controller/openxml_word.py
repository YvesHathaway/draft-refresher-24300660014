from __future__ import annotations

import copy
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr
from zipfile import ZIP_DEFLATED, ZipFile

from .domain import EditOperation

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
XML_NS = "http://www.w3.org/XML/1998/namespace"
W = f"{{{W_NS}}}"
STORY_PART = re.compile(r"word/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$")
REVISION_TAGS = {
    "ins", "del", "moveFrom", "moveTo", "cellIns", "cellDel", "cellMerge",
    "rPrChange", "pPrChange", "tblPrChange", "tblGridChange", "trPrChange", "tcPrChange",
    "numberingChange", "sectPrChange",
}
REVISION_CONTAINERS = {W + name for name in ("ins", "del", "moveFrom", "moveTo")}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _token_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _parse_xml(data: bytes) -> tuple[ET.Element, list[tuple[str, str]]]:
    namespaces: list[tuple[str, str]] = []
    for _, item in ET.iterparse(BytesIO(data), events=("start-ns",)):
        if item not in namespaces:
            namespaces.append(item)
    for prefix, uri in namespaces:
        if not re.fullmatch(r"ns\d+", prefix or ""):
            ET.register_namespace(prefix or "", uri)
    return ET.fromstring(data), namespaces


def _serialize_xml(root: ET.Element, namespaces: list[tuple[str, str]]) -> bytes:
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    declared = {item[1][0] for item in ET.iterparse(BytesIO(data), events=("start-ns",))}
    missing = [(prefix, uri) for prefix, uri in namespaces if prefix not in declared]
    if not missing:
        return data
    text = data.decode("utf-8")
    declaration_end = text.find("?>")
    root_start = text.find("<", declaration_end + 2 if declaration_end >= 0 else 0)
    root_end = text.find(">", root_start)
    attributes = "".join(
        f" {'xmlns' if not prefix else 'xmlns:' + prefix}={quoteattr(uri)}"
        for prefix, uri in missing
    )
    return (text[:root_end] + attributes + text[root_end:]).encode("utf-8")


def _append_text(run: ET.Element, text: str, deleted: bool = False) -> None:
    parts = text.split("\n")
    for index, part in enumerate(parts):
        if index:
            run.append(ET.Element(W + "br"))
        node = ET.Element(W + ("delText" if deleted else "t"))
        if part != part.strip() or "  " in part:
            node.set(f"{{{XML_NS}}}space", "preserve")
        node.text = part
        run.append(node)


def _run_like(run: ET.Element, text: str, deleted: bool = False) -> ET.Element:
    result = ET.Element(run.tag, dict(run.attrib))
    properties = run.find(W + "rPr")
    if properties is not None:
        result.append(copy.deepcopy(properties))
    _append_text(result, text, deleted)
    return result


def _plain_run(text: str) -> ET.Element:
    run = ET.Element(W + "r")
    _append_text(run, text)
    return run


class _RevisionIds:
    def __init__(self, roots: list[ET.Element], author: str):
        values = []
        for root in roots:
            for element in root.iter():
                value = element.get(W + "id")
                if value and value.isdigit():
                    values.append(int(value))
        self.value = max(values, default=0) + 1
        self.author = author
        self.date = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def element(self, name: str) -> ET.Element:
        element = ET.Element(W + name)
        element.set(W + "id", str(self.value))
        element.set(W + "author", self.author)
        element.set(W + "date", self.date)
        self.value += 1
        return element

    def wrap(self, name: str, run: ET.Element) -> ET.Element:
        element = self.element(name)
        element.append(run)
        return element


@dataclass
class _RunInfo:
    run: ET.Element
    parent: ET.Element
    text: str


@dataclass
class _Segment:
    info: _RunInfo
    start: int
    end: int


def _editable_runs(paragraph: ET.Element, parents: dict[ET.Element, ET.Element]) -> list[_RunInfo]:
    result = []
    for run in paragraph.iter(W + "r"):
        current = parents.get(run)
        excluded = False
        while current is not None and current is not paragraph:
            if current.tag in REVISION_CONTAINERS:
                excluded = True
                break
            current = parents.get(current)
        if excluded:
            continue
        children = list(run)
        texts = [child for child in children if child.tag == W + "t"]
        if len(texts) != 1 or any(child.tag not in {W + "rPr", W + "t"} for child in children):
            continue
        text = texts[0].text or ""
        if text:
            result.append(_RunInfo(run, parents[run], text))
    return result


def _visible_start(text: str, needle: str, from_index: int = 0) -> int:
    start = text.find(needle, from_index)
    while start >= 0:
        before = text[start - 1] if start else ""
        after_index = start + len(needle)
        after = text[after_index] if after_index < len(text) else ""
        left_ok = not needle[0].isdigit() or not before or before not in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.,"
        right_ok = not needle[-1].isdigit() or not after or after not in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.,"
        if left_ok and right_ok:
            return start
        start = text.find(needle, start + 1)
    return -1


def _find_match(scope: ET.Element, needle: str, *, numeric_boundaries: bool = True, occurrence: int = 0) -> list[_Segment] | None:
    if not needle:
        raise ValueError("Find text is empty")
    parents = {child: parent for parent in scope.iter() for child in parent}
    paragraphs = [scope] if scope.tag == W + "p" else list(scope.iter(W + "p"))
    remaining = occurrence
    for paragraph in paragraphs:
        runs = _editable_runs(paragraph, parents)
        combined = "".join(item.text for item in runs)
        search_from = 0
        while True:
            start = _visible_start(combined, needle, search_from) if numeric_boundaries else combined.find(needle, search_from)
            if start < 0:
                break
            if remaining == 0:
                end = start + len(needle)
                cursor = 0
                segments = []
                for item in runs:
                    item_end = cursor + len(item.text)
                    local_start = max(start - cursor, 0)
                    local_end = min(end - cursor, len(item.text))
                    if local_start < local_end:
                        segments.append(_Segment(item, local_start, local_end))
                    cursor = item_end
                if segments:
                    return segments
            remaining -= 1
            search_from = start + len(needle)
    return None


def _replace_match(segments: list[_Segment], new_text: str | None, ids: _RevisionIds) -> None:
    for index, segment in enumerate(segments):
        run = segment.info.run
        parent = segment.info.parent
        position = list(parent).index(run)
        prefix = segment.info.text[:segment.start]
        removed = segment.info.text[segment.start:segment.end]
        suffix = segment.info.text[segment.end:]
        replacements = []
        if prefix:
            replacements.append(_run_like(run, prefix))
        if removed:
            replacements.append(ids.wrap("del", _run_like(run, removed, deleted=True)))
        if index == 0 and new_text is not None:
            replacements.append(ids.wrap("ins", _run_like(run, new_text)))
        if suffix:
            replacements.append(_run_like(run, suffix))
        parent.remove(run)
        for offset, element in enumerate(replacements):
            parent.insert(position + offset, element)


def _insert_after_match(segments: list[_Segment], text: str, ids: _RevisionIds) -> None:
    segment = segments[-1]
    run = segment.info.run
    parent = segment.info.parent
    position = list(parent).index(run)
    prefix = segment.info.text[:segment.end]
    suffix = segment.info.text[segment.end:]
    replacements = []
    if prefix:
        replacements.append(_run_like(run, prefix))
    replacements.append(ids.wrap("ins", _run_like(run, text)))
    if suffix:
        replacements.append(_run_like(run, suffix))
    parent.remove(run)
    for offset, element in enumerate(replacements):
        parent.insert(position + offset, element)


def _insert_at_paragraph_start(paragraph: ET.Element, text: str, ids: _RevisionIds) -> None:
    parents = {child: parent for parent in paragraph.iter() for child in parent}
    runs = _editable_runs(paragraph, parents)
    if runs:
        run = runs[0].run
        parent = runs[0].parent
        parent.insert(list(parent).index(run), ids.wrap("ins", _run_like(run, text)))
    else:
        paragraph.append(ids.wrap("ins", _plain_run(text)))


DIFF_TOKEN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|[A-Za-z]+|\s+|.", re.DOTALL)


def _segment_occurrence(tokens: list[str], end: int, segment: list[str]) -> int:
    width = len(segment)
    return sum(1 for index in range(max(0, end - width + 1)) if tokens[index:index + width] == segment)


def _paragraph_visible_text(paragraph: ET.Element) -> str:
    return "".join(node.text or "" for node in paragraph.iter(W + "t"))


def _range_segments(paragraph: ET.Element, start: int, end: int) -> list[_Segment]:
    parents = {child: parent for parent in paragraph.iter() for child in parent}
    segments = []
    cursor = 0
    for run in paragraph.iter(W + "r"):
        current = parents.get(run)
        excluded = False
        while current is not None and current is not paragraph:
            if current.tag in {W + "del", W + "moveFrom"}:
                excluded = True
                break
            current = parents.get(current)
        if excluded:
            continue
        texts = [child for child in run if child.tag == W + "t"]
        if not texts:
            continue
        text = "".join(node.text or "" for node in texts)
        run_end = cursor + len(text)
        local_start = max(start - cursor, 0)
        local_end = min(end - cursor, len(text))
        if local_start < local_end:
            if any(child.tag not in {W + "rPr", W + "t"} for child in run):
                raise ValueError("The targeted range crosses an unsupported Word run")
            segments.append(_Segment(_RunInfo(run, parents[run], text), local_start, local_end))
        cursor = run_end
    if cursor < end or not segments:
        raise ValueError("The targeted range is outside the paragraph text")
    return segments


def _update_range(paragraph: ET.Element, start: int, end: int, old_text: str, new_text: str, ids: _RevisionIds) -> None:
    current = _paragraph_visible_text(paragraph)
    if start < 0 or end > len(current) or current[start:end] != old_text:
        raise ValueError(f"Range content changed or does not match: {start}-{end}")
    _replace_match(_range_segments(paragraph, start, end), new_text, ids)


def _update_paragraph(paragraph: ET.Element, old_text: str, new_text: str, ids: _RevisionIds) -> None:
    current = "".join(node.text or "" for node in paragraph.iter(W + "t"))
    if current != old_text:
        raise ValueError("Paragraph content changed before the requested update")
    old_tokens = DIFF_TOKEN.findall(old_text)
    new_tokens = DIFF_TOKEN.findall(new_text)
    matcher = difflib.SequenceMatcher(a=old_tokens, b=new_tokens, autojunk=False)
    for tag, i1, i2, j1, j2 in reversed(matcher.get_opcodes()):
        if tag == "equal":
            continue
        old_segment = "".join(old_tokens[i1:i2])
        new_segment = "".join(new_tokens[j1:j2])
        if tag == "insert":
            prefix = "".join(old_tokens[:i1])
            if prefix:
                match = _find_match(paragraph, prefix, numeric_boundaries=False)
                if match is None:
                    raise ValueError("Paragraph insertion anchor not found")
                _insert_after_match(match, new_segment, ids)
            else:
                _insert_at_paragraph_start(paragraph, new_segment, ids)
            continue
        occurrence = _segment_occurrence(old_tokens, i1, old_tokens[i1:i2])
        match = _find_match(paragraph, old_segment, numeric_boundaries=False, occurrence=occurrence)
        if match is None:
            raise ValueError(f"Paragraph update target not found: {tag} {old_segment[:80]!r} in {old_text[:120]!r}")
        _replace_match(match, new_segment if tag == "replace" else None, ids)


def _insert_at_end(root: ET.Element, text: str, ids: _RevisionIds) -> None:
    body = root.find(W + "body")
    if body is None:
        raise ValueError("Document body is missing")
    paragraph = ET.Element(W + "p")
    paragraph.append(ids.wrap("ins", _plain_run(text)))
    section = body.find(W + "sectPr")
    body.insert(len(body) if section is None else list(body).index(section), paragraph)


def _insert_at_bookmark(root: ET.Element, target: str, text: str, ids: _RevisionIds) -> bool:
    name = target.removeprefix("bookmark:")
    start = next((item for item in root.iter(W + "bookmarkStart") if item.get(W + "name") == name), None)
    if start is None:
        return False
    bookmark_id = start.get(W + "id")
    marker = next((item for item in root.iter(W + "bookmarkEnd") if item.get(W + "id") == bookmark_id), start)
    parents = {child: parent for parent in root.iter() for child in parent}
    parent = parents[marker]
    parent.insert(list(parent).index(marker) + 1, ids.wrap("ins", _plain_run(text)))
    return True


def _table_location(target: str, kind: str, count: int) -> list[int]:
    parts = target.split(":")
    if len(parts) != count or parts[0] != "table" or parts[2] != kind:
        raise ValueError(f"Invalid table target: {target}")
    try:
        values = [int(parts[index]) for index in (1, *range(3, len(parts)))]
    except ValueError as exc:
        raise ValueError(f"Invalid table target: {target}") from exc
    if any(value < 1 for value in values):
        raise ValueError(f"Invalid table target: {target}")
    return values


def _table(document: ET.Element, index: int) -> ET.Element:
    tables = list(document.iter(W + "tbl"))
    if index > len(tables):
        raise ValueError(f"Table is outside the document: {index}")
    return tables[index - 1]


def _update_table_cell(document: ET.Element, operation: EditOperation, ids: _RevisionIds) -> None:
    table_index, row_index, column_index = _table_location(operation.target, "cell", 5)
    table = _table(document, table_index)
    rows = table.findall(W + "tr")
    if row_index > len(rows):
        raise ValueError(f"Table row is outside the table: {operation.target}")
    cells = rows[row_index - 1].findall(W + "tc")
    if column_index > len(cells):
        raise ValueError(f"Table cell is outside the table: {operation.target}")
    cell = cells[column_index - 1]
    paragraphs = cell.findall(W + "p")
    if not paragraphs:
        paragraph = ET.Element(W + "p")
        cell.append(paragraph)
        paragraphs = [paragraph]
    if len(paragraphs) != 1:
        raise ValueError("Cross-paragraph table-cell replacement is unsupported")
    paragraph = paragraphs[0]
    parents = {child: parent for parent in paragraph.iter() for child in parent}
    old_text = "".join(item.text for item in _editable_runs(paragraph, parents))
    new_text = _token_text(operation.new_value)
    if not old_text:
        paragraph.append(ids.wrap("ins", _plain_run(new_text)))
        return
    match = _find_match(paragraph, old_text)
    if match is None:
        raise ValueError(f"Unsupported table-cell content: {operation.target}")
    _replace_match(match, new_text, ids)


def _insert_table_column(document: ET.Element, operation: EditOperation, ids: _RevisionIds) -> None:
    table_index, column_index = _table_location(operation.target, "column", 4)
    table = _table(document, table_index)
    rows = table.findall(W + "tr")
    if not rows:
        raise ValueError("Cannot insert a column into an empty table")
    current_columns = max(len(row.findall(W + "tc")) for row in rows)
    if column_index > current_columns + 1:
        raise ValueError(f"Table column is outside the table: {operation.target}")
    grid = table.find(W + "tblGrid")
    if grid is not None:
        previous = ET.Element(W + "tblGrid")
        for column in grid.findall(W + "gridCol"):
            previous.append(copy.deepcopy(column))
        new_column = ET.Element(W + "gridCol")
        grid.insert(min(column_index - 1, len(grid)), new_column)
        change = ids.element("tblGridChange")
        change.append(previous)
        grid.append(change)
    values = operation.new_value if isinstance(operation.new_value, list) else []
    for row_index, row in enumerate(rows):
        cells = row.findall(W + "tc")
        cell = ET.Element(W + "tc")
        properties = ET.SubElement(cell, W + "tcPr")
        properties.append(ids.element("cellIns"))
        paragraph = ET.SubElement(cell, W + "p")
        value = _token_text(values[row_index]) if row_index < len(values) else ""
        if value:
            paragraph.append(ids.wrap("ins", _plain_run(value)))
        row.insert(min(column_index - 1, len(row)), cell)


def _revision_count(roots: list[ET.Element]) -> int:
    return sum(1 for root in roots for element in root.iter() if element.tag.startswith(W) and element.tag[len(W):] in REVISION_TAGS)


def _comment_count(entries: dict[str, bytes]) -> int:
    data = entries.get("word/comments.xml")
    if data is None:
        return 0
    root, _ = _parse_xml(data)
    return len(list(root.iter(W + "comment")))


def inspect_docx(path: str | Path) -> dict[str, int]:
    with ZipFile(path) as archive:
        corrupt = archive.testzip()
        if corrupt:
            raise ValueError(f"Corrupt DOCX member: {corrupt}")
        entries = {item.filename: archive.read(item) for item in archive.infolist() if not item.is_dir()}
    roots = [_parse_xml(data)[0] for name, data in entries.items() if STORY_PART.fullmatch(name)]
    if not roots:
        raise ValueError("DOCX main document is missing")
    return {
        "revision_count": _revision_count(roots),
        "comment_count": _comment_count(entries),
    }


def locate_range_edits(source_path: str | Path, edits: list[dict[str, str]], occurrence: str | int | None = None) -> dict[str, Any]:
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Source document not found: {source}")
    if not edits:
        raise ValueError("At least one edit is required")
    for edit in edits:
        if not edit.get("old_value") or edit.get("new_value") is None:
            raise ValueError("Every edit requires old_value and new_value")
    with ZipFile(source) as archive:
        root = _parse_xml(archive.read("word/document.xml"))[0]
    paragraphs = list(root.iter(W + "p"))
    matches = []
    errors = []
    operations = []
    source_hash = sha256_file(source)
    for edit_index, edit in enumerate(edits):
        old_value = _token_text(edit["old_value"])
        new_value = _token_text(edit["new_value"])
        found = []
        for paragraph_index, paragraph in enumerate(paragraphs, 1):
            text = _paragraph_visible_text(paragraph)
            start = _visible_start(text, old_value)
            while start >= 0:
                end = start + len(old_value)
                found.append({
                    "edit_index": edit_index, "old_value": old_value, "new_value": new_value,
                    "paragraph": paragraph_index, "start": start, "end": end,
                    "preview": text[max(0, start - 20):min(len(text), end + 20)],
                })
                start = _visible_start(text, old_value, start + max(1, len(old_value)))
        matches.extend(found)
        if not found:
            errors.append({"edit_index": edit_index, "old_value": old_value, "error": "旧值未找到"})
            continue
        if occurrence is None:
            if len(found) > 1:
                continue
            selected = found
        elif occurrence == "all":
            selected = found
        elif isinstance(occurrence, int) and 1 <= occurrence <= len(found):
            selected = [found[occurrence - 1]]
        else:
            raise ValueError(f"Invalid occurrence selection: {occurrence}")
        for match in selected:
            identity = hashlib.sha256(json.dumps({
                "source_sha256": source_hash, "paragraph": match["paragraph"],
                "start": match["start"], "end": match["end"], "old": old_value, "new": new_value,
            }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            operations.append({
                "target": f"paragraph:{match['paragraph']}:{match['start']}:{match['end']}",
                "evidence": edit.get("evidence", "chat-confirmed-update"),
                "operation": "range_update", "old_value": old_value, "new_value": new_value,
                "review_required": False,
                "idempotency_key": identity[:32],
            })
    requires_selection = any(
        len([match for match in matches if match["edit_index"] == edit_index]) > 1
        and not any(operation["old_value"] == edits[edit_index]["old_value"] for operation in operations)
        for edit_index in range(len(edits))
    )
    operations.sort(key=lambda operation: tuple(int(part) for part in operation["target"].split(":")[1:]), reverse=True)
    ranges = sorted((int(operation["target"].split(":")[1]), int(operation["target"].split(":")[2]), int(operation["target"].split(":")[3])) for operation in operations)
    for previous, current in zip(ranges, ranges[1:]):
        if previous[0] == current[0] and current[1] < previous[2]:
            raise ValueError("编辑范围重叠，请拆分或修改旧值")
    status = "ready" if operations and not errors and not requires_selection else "needs_selection" if requires_selection else "error"
    return {"source": str(source), "status": status, "matches": matches, "errors": errors, "requires_selection": requires_selection, "operations": operations}


@dataclass
class LocalArtifactResult:
    path: str
    sha256: str
    revision_count: int
    existing_revision_count: int
    comment_count: int
    failures: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OpenXmlWordEngine:
    def __init__(self, artifact_root: str | Path, author: str = "DR Local Worker"):
        self.root = Path(artifact_root).expanduser().resolve()
        self.author = author
        self.root.mkdir(parents=True, exist_ok=True)

    def apply_batch(self, source_path: str | Path, run_id: str, candidate_id: str, operations: list[EditOperation]) -> LocalArtifactResult:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Source document not found: {source}")
        if source.suffix.lower() != ".docx":
            raise ValueError("The local worker accepts .docx files")
        if not run_id or not candidate_id:
            raise ValueError("run_id and candidate_id are required")
        keys = [item.idempotency_key for item in operations]
        if any(not item.evidence.strip() for item in operations):
            raise ValueError("Every operation requires evidence")
        if any(not item.target.strip() for item in operations):
            raise ValueError("Every operation requires a target")
        if len(keys) != len(set(keys)) or any(not key.strip() for key in keys):
            raise ValueError("Operation idempotency keys must be nonempty and unique")
        original_sha256 = sha256_file(source)
        operation_data = [item.model_dump(mode="json") for item in operations]
        identity = hashlib.sha256(json.dumps({
            "source_sha256": original_sha256,
            "run_id": run_id,
            "candidate_id": candidate_id,
            "operations": operation_data,
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        receipt = self.root / "batches" / identity / "result.json"
        if receipt.is_file():
            saved = json.loads(receipt.read_text(encoding="utf-8"))
            if sha256_file(saved["path"]) == saved["sha256"]:
                return LocalArtifactResult(**saved)
        with ZipFile(source) as archive:
            infos = archive.infolist()
            entries = {item.filename: archive.read(item) for item in infos if not item.is_dir()}
        if "word/document.xml" not in entries:
            raise ValueError("Invalid DOCX: word/document.xml is missing")
        parsed = {name: _parse_xml(data) for name, data in entries.items() if STORY_PART.fullmatch(name)}
        roots = [value[0] for value in parsed.values()]
        document = parsed["word/document.xml"][0]
        before = inspect_docx(source)
        ids = _RevisionIds(roots + [_parse_xml(entries["word/comments.xml"])[0]] if "word/comments.xml" in entries else roots, self.author)
        changed: set[str] = set()
        for operation in operations:
            if operation.operation == "range_update":
                parts = operation.target.split(":")
                if len(parts) != 4 or parts[0] != "paragraph" or not all(part.isdigit() for part in parts[1:]):
                    raise ValueError(f"Invalid range target: {operation.target}")
                index, start, end = (int(part) for part in parts[1:])
                paragraphs = list(document.iter(W + "p"))
                if index < 1 or index > len(paragraphs):
                    raise ValueError(f"Paragraph is outside the document: {operation.target}")
                old_text = _token_text(operation.old_value)
                new_text = _token_text(operation.new_value)
                if end <= start or end - start != len(old_text):
                    raise ValueError(f"Invalid range bounds: {operation.target}")
                try:
                    _update_range(paragraphs[index - 1], start, end, old_text, new_text, ids)
                except ValueError as exc:
                    raise ValueError(f"{operation.target}: {exc}") from exc
                changed.add("word/document.xml")
                continue
            if operation.operation == "paragraph_update":
                parts = operation.target.split(":")
                if len(parts) != 2 or parts[0] != "paragraph" or not parts[1].isdigit():
                    raise ValueError(f"Invalid paragraph target: {operation.target}")
                index = int(parts[1])
                paragraphs = list(document.iter(W + "p"))
                if index < 1 or index > len(paragraphs):
                    raise ValueError(f"Paragraph is outside the document: {operation.target}")
                try:
                    _update_paragraph(paragraphs[index - 1], _token_text(operation.old_value), _token_text(operation.new_value), ids)
                except ValueError as exc:
                    raise ValueError(f"{operation.target}: {exc}") from exc
                changed.add("word/document.xml")
                continue
            if operation.operation == "table_update_cell":
                _update_table_cell(document, operation, ids)
                changed.add("word/document.xml")
                continue
            if operation.operation == "table_insert_column":
                _insert_table_column(document, operation, ids)
                changed.add("word/document.xml")
                continue
            if operation.operation == "insert" and operation.target == "document:end":
                _insert_at_end(document, _token_text(operation.new_value), ids)
                changed.add("word/document.xml")
                continue
            applied = False
            for name, (root, _) in parsed.items():
                if operation.operation == "insert" and operation.target.startswith("bookmark:"):
                    applied = _insert_at_bookmark(root, operation.target, _token_text(operation.new_value), ids)
                else:
                    needle = _token_text(operation.old_value) or operation.target
                    match = _find_match(root, needle)
                    if match is None:
                        continue
                    if operation.operation == "insert":
                        _insert_after_match(match, _token_text(operation.new_value), ids)
                    elif operation.operation == "replace":
                        _replace_match(match, _token_text(operation.new_value), ids)
                    elif operation.operation == "delete":
                        _replace_match(match, None, ids)
                    else:
                        raise ValueError(f"Unsupported operation: {operation.operation}")
                    applied = True
                if applied:
                    changed.add(name)
                    break
            if not applied:
                raise ValueError(f"Target text not found: {operation.target[:100]}")
        settings_name = "word/settings.xml"
        if settings_name in entries:
            settings, settings_namespaces = _parse_xml(entries[settings_name])
        else:
            settings = ET.Element(W + "settings")
            settings_namespaces = [("w", W_NS)]
            infos = self._add_settings_relationships(entries, infos)
        if settings.find(W + "trackRevisions") is None:
            track = ET.Element(W + "trackRevisions")
            anchor = next((child for child in settings if child.tag in {W + name for name in ("documentProtection", "autoFormatOverride", "styleLockTheme", "styleLockQFSet", "defaultTabStop")}), None)
            settings.insert(len(settings) if anchor is None else list(settings).index(anchor), track)
        update_fields = settings.find(W + "updateFields")
        if update_fields is None:
            update_fields = ET.Element(W + "updateFields")
            anchor = next((child for child in settings if child.tag in {W + name for name in ("hdrShapeDefaults", "footnotePr", "endnotePr", "compat", "docVars", "rsids", "mathPr")}), None)
            settings.insert(len(settings) if anchor is None else list(settings).index(anchor), update_fields)
        update_fields.set(W + "val", "true")
        parsed[settings_name] = (settings, settings_namespaces)
        changed.add(settings_name)
        for name in changed:
            root, namespaces = parsed[name]
            entries[name] = _serialize_xml(root, namespaces)
        working = self.root / "work" / identity / self._updating_name(source.name)
        working.parent.mkdir(parents=True, exist_ok=True)
        temporary = working.with_name(working.name + ".tmp")
        try:
            with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
                written = set()
                for info in infos:
                    if info.is_dir() or info.filename in written:
                        continue
                    archive.writestr(info, entries[info.filename])
                    written.add(info.filename)
                for name, data in entries.items():
                    if name not in written:
                        archive.writestr(name, data)
            after = inspect_docx(temporary)
            if after["comment_count"] != before["comment_count"]:
                raise ValueError("Existing Word comments were not preserved")
            if after["revision_count"] < before["revision_count"]:
                raise ValueError("Existing Word revisions were lost")
            if operations and after["revision_count"] == before["revision_count"]:
                raise ValueError("No native Word revisions were recorded")
            if sha256_file(source) != original_sha256:
                raise ValueError("The source document changed during processing")
            final_sha256 = sha256_file(temporary)
            final = self.root / "content" / final_sha256[:2] / final_sha256 / working.name
            final.parent.mkdir(parents=True, exist_ok=True)
            if final.exists():
                if sha256_file(final) != final_sha256:
                    raise ValueError("A content-addressed artifact has different content")
                temporary.unlink()
            else:
                os.replace(temporary, final)
            verified = inspect_docx(final)
            result = LocalArtifactResult(
                path=str(final), sha256=final_sha256,
                revision_count=verified["revision_count"],
                existing_revision_count=before["revision_count"],
                comment_count=verified["comment_count"], failures=[],
            )
            manifest = {
                "run_id": run_id, "candidate_id": candidate_id,
                "original_sha256": original_sha256, "artifact_sha256": final_sha256,
                **result.to_dict(), "operations": operation_data,
                "engine": "OPENXML", "verified_at": datetime.now(timezone.utc).isoformat(),
            }
            manifest_path = final.with_name(final.name + ".manifest.json")
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            receipt.parent.mkdir(parents=True, exist_ok=True)
            receipt.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _updating_name(name: str) -> str:
        path = Path(name)
        stem = path.stem.removesuffix("_更新中")
        return stem + "_更新中" + path.suffix

    @staticmethod
    def _add_settings_relationships(entries: dict[str, bytes], infos: list[Any]) -> list[Any]:
        rels_name = "word/_rels/document.xml.rels"
        if rels_name in entries:
            rels, namespaces = _parse_xml(entries[rels_name])
        else:
            rels = ET.Element(f"{{{PKG_REL_NS}}}Relationships")
            namespaces = [("", PKG_REL_NS)]
        relationship_type = R_NS + "/settings"
        if not any(item.get("Type") == relationship_type for item in rels):
            used = {item.get("Id") for item in rels}
            index = 1
            while f"rId{index}" in used:
                index += 1
            relationship = ET.SubElement(rels, f"{{{PKG_REL_NS}}}Relationship")
            relationship.set("Id", f"rId{index}")
            relationship.set("Type", relationship_type)
            relationship.set("Target", "settings.xml")
        entries[rels_name] = _serialize_xml(rels, namespaces)
        content_types_name = "[Content_Types].xml"
        if content_types_name in entries:
            content_types, ct_namespaces = _parse_xml(entries[content_types_name])
            if not any(item.get("PartName") == "/word/settings.xml" for item in content_types):
                override = ET.SubElement(content_types, f"{{{CT_NS}}}Override")
                override.set("PartName", "/word/settings.xml")
                override.set("ContentType", "application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml")
            entries[content_types_name] = _serialize_xml(content_types, ct_namespaces)
        return infos


def default_artifact_root() -> Path:
    if os.environ.get("DR_ARTIFACT_DIR"):
        return Path(os.environ["DR_ARTIFACT_DIR"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "dr" / "artifacts"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "dr" / "artifacts"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "dr" / "artifacts"


def open_in_word(path: str | Path) -> None:
    artifact = Path(path).expanduser().resolve()
    if not artifact.is_file():
        raise FileNotFoundError(f"Artifact not found: {artifact}")
    if sys.platform == "darwin":
        subprocess.run(["open", "-a", "Microsoft Word", str(artifact)], check=True)
        return
    if os.name == "nt":
        escaped = str(artifact).replace("'", "''")
        script = f"$word = New-Object -ComObject Word.Application; $word.Visible = $true; $word.Documents.Open('{escaped}')"
        subprocess.Popen(["powershell", "-NoProfile", "-STA", "-Command", script])
        return
    raise RuntimeError("Microsoft Word display is supported on macOS and Windows")
