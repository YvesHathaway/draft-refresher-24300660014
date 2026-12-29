from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET

import openpyxl
from openpyxl.utils.datetime import from_excel
from pydantic import BaseModel, Field

from .domain import DomainError, EditOperation, Unit

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NS = {"w": W[1:-1]}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_text(element: Any, include_deleted: bool = False) -> str:
    if element.tag in {W + "del", W + "moveFrom"} and not include_deleted:
        return ""
    if element.tag in {W + "t", W + "delText"}:
        return element.text or ""
    if element.tag == W + "tab":
        return "\t"
    if element.tag == W + "br":
        return "\n"
    return "".join(render_text(child, include_deleted) for child in element)


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


class DocxDocument:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        try:
            with ZipFile(self.path) as archive:
                names = set(archive.namelist())
                self.document_root = ET.fromstring(archive.read("word/document.xml"))
                self.settings_root = ET.fromstring(archive.read("word/settings.xml")) if "word/settings.xml" in names else None
                self.application = None
                if "docProps/app.xml" in names:
                    app = ET.fromstring(archive.read("docProps/app.xml"))
                    for child in app:
                        if child.tag.endswith("Application"):
                            self.application = child.text
                self.comment_count = 0
                if "word/comments.xml" in names:
                    comments = ET.fromstring(archive.read("word/comments.xml"))
                    self.comment_count = len(comments.findall("w:comment", NS))
        except (OSError, BadZipFile, KeyError, ET.ParseError) as exc:
            raise DomainError(f"Invalid or unreadable DOCX file: {self.path}") from exc
        self.paragraphs = self.document_root.findall(".//w:p", NS)
        self.tables = self.document_root.findall(".//w:tbl", NS)

    def metadata(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "paragraphs": len(self.paragraphs),
            "tables": len(self.tables),
            "insertions": len(self.document_root.findall(".//w:ins", NS)),
            "deletions": len(self.document_root.findall(".//w:del", NS)),
            "comments": self.comment_count,
            "track_changes": self.settings_root is not None and (self.settings_root.find("w:trackRevisions", NS) is not None or self.settings_root.find("w:trackChanges", NS) is not None),
            "application": self.application,
            "sha256": sha256_file(self.path),
        }

    def paragraph_texts(self, include_deleted: bool = False) -> list[str]:
        return [clean_text(render_text(paragraph, include_deleted)) for paragraph in self.paragraphs]

    def table_rows(self, table_index: int, include_deleted: bool = False) -> list[list[str]]:
        table = self.tables[table_index]
        return [[clean_text(render_text(cell, include_deleted)) for cell in row.findall("w:tc", NS)] for row in table.findall("w:tr", NS)]


class StatementMapping(BaseModel):
    word_table_index: int = Field(ge=0)
    source_sheets: list[str]
    current_column: str
    prior_column: str
    period_label: str
    new_column_index: int = Field(default=2, ge=1)
    word_prior_column: int = Field(default=1, ge=0)
    source_unit: Unit = Unit.YUAN
    target_unit: Unit = Unit.WAN_YUAN


@dataclass
class MappingResult:
    table_index: int
    prior_matches: int = 0
    mismatches: list[dict[str, Any]] = field(default_factory=list)
    q1_numeric_cells: int = 0
    operation: EditOperation | None = None


_CURRENCY_FACTORS = {Unit.YUAN: Decimal(1), Unit.WAN_YUAN: Decimal(10_000), Unit.YI_YUAN: Decimal(100_000_000)}


def normalize_label(value: Any) -> str:
    text = clean_text(str(value or ""))
    text = text.replace("应收账款融资", "应收款项融资").replace("，", ",").replace("：", ":")
    text = re.sub(r"^[一二三四五六七八九十]+、", "", text)
    text = re.sub(r"^(其中|减|加)[:：]?", "", text)
    return re.sub(r"[\s:：,，、()（）_*\-]", "", text)


def decimal_value(value: Any) -> Decimal | None:
    if value is None or isinstance(value, (datetime, date)):
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "").replace("%", "")
        if not value or value in {"-", "--", "—"}:
            return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def convert_number(value: Any, source_unit: Unit, target_unit: Unit) -> Decimal | None:
    number = decimal_value(value)
    if number is None:
        return None
    if source_unit in _CURRENCY_FACTORS and target_unit in _CURRENCY_FACTORS:
        return number * _CURRENCY_FACTORS[source_unit] / _CURRENCY_FACTORS[target_unit]
    if {source_unit, target_unit} == {Unit.RATIO, Unit.PERCENT}:
        return number * (Decimal(100) if source_unit == Unit.RATIO else Decimal("0.01"))
    if source_unit == target_unit:
        return number
    raise DomainError(f"Cannot convert {source_unit} to {target_unit}")


def rounded(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def source_header(value: Any, fallback: str) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            converted = from_excel(value)
            if isinstance(converted, (datetime, date)):
                return f"{converted.year}年{converted.month}月末"
        except (ValueError, OverflowError):
            pass
    if isinstance(value, (datetime, date)):
        return f"{value.year}年{value.month}月末"
    return clean_text(str(value)) if value is not None else fallback


def map_statement_to_word(workbook_path: str | Path, document: DocxDocument, mapping: StatementMapping, run_id: str, candidate_id: str) -> MappingResult:
    workbook = openpyxl.load_workbook(workbook_path, data_only=True)
    source: dict[str, tuple[Any, Any, str, int]] = {}
    for sheet_name in mapping.source_sheets:
        if sheet_name not in workbook.sheetnames:
            raise DomainError(f"Missing source sheet: {sheet_name}")
        sheet = workbook[sheet_name]
        for row in range(1, sheet.max_row + 1):
            label = normalize_label(sheet.cell(row, 1).value)
            if label and label not in {"项目", "附注"}:
                source[label] = (
                    sheet[f"{mapping.current_column}{row}"].value,
                    sheet[f"{mapping.prior_column}{row}"].value,
                    sheet_name,
                    row,
                )
    rows = document.table_rows(mapping.word_table_index)
    result = MappingResult(table_index=mapping.word_table_index)
    values: list[str] = []
    for row_index, row in enumerate(rows):
        if not row:
            values.append("")
            continue
        raw_label = row[0]
        label = normalize_label(raw_label)
        if row_index == 0:
            values.append(mapping.period_label)
            continue
        if label not in source:
            values.append("")
            continue
        current, prior, sheet_name, source_row = source[label]
        expected_prior = rounded(convert_number(prior, mapping.source_unit, mapping.target_unit))
        actual_prior = decimal_value(row[mapping.word_prior_column]) if len(row) > mapping.word_prior_column else None
        if expected_prior is not None and actual_prior is not None:
            if abs(expected_prior - actual_prior) <= Decimal("0.01"):
                result.prior_matches += 1
            else:
                result.mismatches.append({"label": raw_label, "word": str(actual_prior), "source": str(expected_prior), "location": f"{sheet_name}!{mapping.prior_column}{source_row}"})
        current_value = rounded(convert_number(current, mapping.source_unit, mapping.target_unit))
        if current_value is None:
            values.append("")
        else:
            result.q1_numeric_cells += 1
            values.append(format(current_value, "f"))
    if result.mismatches:
        return result
    if rows and any(mapping.period_label in cell for cell in rows[0]):
        raise DomainError(f"Reporting period already exists in table {mapping.word_table_index + 1}")
    evidence = f"{Path(workbook_path).name}:{'/'.join(mapping.source_sheets)}:{mapping.current_column}"
    idempotency_key = hashlib.sha256(f"{run_id}:{candidate_id}:{mapping.word_table_index}:{mapping.period_label}:{mapping.new_column_index}".encode()).hexdigest()
    result.operation = EditOperation(
        target=f"table:{mapping.word_table_index + 1}:column:{mapping.new_column_index}",
        evidence=evidence,
        operation="table_insert_column",
        new_value=values,
        idempotency_key=idempotency_key,
    )
    return result
