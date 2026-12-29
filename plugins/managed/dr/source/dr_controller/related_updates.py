from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from .documents import DocxDocument, W, clean_text, decimal_value, normalize_label, sha256_file
from .openxml_word import _paragraph_visible_text, locate_range_edits

_NUMBER = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.,])")
_YEAR = re.compile(r"(20\d{2})年(?:度)?")
_METRICS = {"收入", "成本", "占比", "毛利", "毛利率", "利润"}
_REVENUE_LABELS = {"主营业务收入", "营业收入", "营业总收入"}
_TOTAL_LABELS = {"合计", "总计"}
_GROSS_MARGIN_LABELS = {"销售毛利率", "营业毛利率", "主营业务毛利率"}
_NET_MARGIN_LABELS = {"净利润率", "销售净利率"}


@dataclass
class _Cell:
    table: int
    row: int
    column: int
    text: str
    paragraphs: list[tuple[int, str]]


@dataclass
class _Table:
    index: int
    rows: list[list[str]]
    cells: list[list[_Cell]]
    years: dict[int, str]
    metrics: dict[int, str]
    data_start: int

    def label(self, row: int) -> str:
        if row >= len(self.rows) or not self.rows[row]:
            return ""
        return normalize_label(self.rows[row][0])


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _percent(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}%"


def _operation(source_hash: str, paragraph: int, start: int, end: int, old: str, new: str, evidence: str) -> dict[str, Any]:
    identity = hashlib.sha256(json.dumps({
        "source_sha256": source_hash, "paragraph": paragraph, "start": start,
        "end": end, "old": old, "new": new,
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "target": f"paragraph:{paragraph}:{start}:{end}", "evidence": evidence,
        "operation": "range_update", "old_value": old, "new_value": new,
        "review_required": True, "idempotency_key": identity[:32],
    }


def _numeric_spans(text: str, expected: Decimal) -> list[tuple[int, int, str]]:
    result = []
    for match in _NUMBER.finditer(text):
        if match.end() < len(text) and text[match.end()] == "%":
            continue
        if match.start() and text[match.start() - 1] == "-" and expected >= 0:
            continue
        value = decimal_value(match.group())
        if value is not None and value == expected:
            result.append((match.start(), match.end(), match.group()))
    return result


def _tables(document: DocxDocument) -> tuple[list[_Table], dict[int, tuple[_Table, int, int]]]:
    result = []
    paragraph_cells: dict[int, tuple[_Table, int, int]] = {}
    paragraph_indexes = {id(paragraph): index for index, paragraph in enumerate(document.paragraphs, 1)}
    for table_index, table_xml in enumerate(document.tables, 1):
        rows = document.table_rows(table_index - 1)
        cells: list[list[_Cell]] = []
        for row_index, row_xml in enumerate(table_xml.findall(W + "tr")):
            row_cells = []
            for column_index, cell_xml in enumerate(row_xml.findall(W + "tc")):
                paragraphs = []
                for paragraph in cell_xml.iter(W + "p"):
                    paragraph_index = paragraph_indexes.get(id(paragraph))
                    if paragraph_index is not None:
                        paragraphs.append((paragraph_index, _paragraph_visible_text(paragraph)))
                cell = _Cell(table_index, row_index, column_index, rows[row_index][column_index], paragraphs)
                row_cells.append(cell)
                for paragraph_index, _ in paragraphs:
                    paragraph_cells[paragraph_index] = (None, row_index, column_index)
            cells.append(row_cells)
        year_row = -1
        year_cells: dict[int, str] = {}
        for row_index, row in enumerate(rows[:3]):
            found = {column: match.group(1) for column, value in enumerate(row) if (match := _YEAR.search(value))}
            if len(found) >= 2:
                year_row = row_index
                logical_column = 0
                header_xml = table_xml.findall(W + "tr")[row_index]
                for physical_column, cell_xml in enumerate(header_xml.findall(W + "tc")):
                    span_node = cell_xml.find(f"{W}tcPr/{W}gridSpan")
                    span = int(span_node.get(W + "val", "1")) if span_node is not None else 1
                    if physical_column in found:
                        for column in range(logical_column, logical_column + span):
                            year_cells[column] = found[physical_column]
                    logical_column += span
                break
        if year_row < 0:
            table = _Table(table_index, rows, cells, {}, {}, 1)
            result.append(table)
            for row_index, row in enumerate(cells):
                for column_index, cell in enumerate(row):
                    for paragraph_index, _ in cell.paragraphs:
                        paragraph_cells[paragraph_index] = (table, row_index, column_index)
            continue
        subheader = False
        if year_row + 1 < len(rows):
            candidate = rows[year_row + 1]
            subheader = sum(clean_text(value) in _METRICS for value in candidate) >= 2
        years: dict[int, str] = {}
        metrics: dict[int, str] = {}
        current_year = None
        width = max((len(row) for row in rows), default=0)
        for column in range(width):
            if column in year_cells:
                current_year = year_cells[column]
            if current_year is not None and (subheader or column in year_cells):
                years[column] = current_year
            if subheader and column < len(rows[year_row + 1]):
                metric = clean_text(rows[year_row + 1][column])
                if metric in _METRICS:
                    metrics[column] = metric
        table = _Table(table_index, rows, cells, years, metrics, year_row + (2 if subheader else 1))
        result.append(table)
        for row_index, row in enumerate(cells):
            for column_index, cell in enumerate(row):
                for paragraph_index, _ in cell.paragraphs:
                    paragraph_cells[paragraph_index] = (table, row_index, column_index)
    return result, paragraph_cells


def _cell_at(table: _Table, row_label: str, year: str, metric: str | None = None) -> _Cell | None:
    wanted = normalize_label(row_label)
    matches = []
    for row_index in range(table.data_start, len(table.rows)):
        if table.label(row_index) != wanted:
            continue
        for column, cell in enumerate(table.cells[row_index]):
            if table.years.get(column) != year:
                continue
            if metric is not None and table.metrics.get(column) != metric:
                continue
            if decimal_value(cell.text) is not None:
                matches.append(cell)
    return matches[0] if len(matches) == 1 else None


def _belongs_to_statement(tables: list[_Table], candidate: _Table, statement: _Table) -> bool:
    earlier = []
    for table in tables:
        if table.index >= candidate.index:
            break
        labels = {table.label(row) for row in range(table.data_start, len(table.rows))}
        if labels & _REVENUE_LABELS:
            earlier.append(table)
    return bool(earlier) and earlier[-1].index == statement.index


def _cell_location(cell: _Cell) -> dict[str, Any]:
    return {"表格": cell.table, "行": cell.row + 1, "列": cell.column + 1}


def _cell_operation(source_hash: str, cell: _Cell, new_value: str, evidence: str) -> dict[str, Any] | None:
    candidates = []
    for paragraph, text in cell.paragraphs:
        start = text.find(cell.text)
        if start >= 0:
            candidates.append((paragraph, start))
    if len(candidates) != 1:
        return None
    paragraph, start = candidates[0]
    return _operation(source_hash, paragraph, start, start + len(cell.text), cell.text, new_value, evidence)


def _derived_item(source_hash: str, cell: _Cell, new_value: str, subject: str, formula: str, assumption: str) -> dict[str, Any] | None:
    operation = _cell_operation(source_hash, cell, new_value, f"关联计算：{formula}；{assumption}")
    if operation is None:
        return None
    return {
        "位置": f"表格{cell.table} 第{cell.row + 1}行第{cell.column + 1}列",
        **_cell_location(cell), "科目": subject, "旧值": cell.text, "新值": new_value,
        "计算依据": formula, "假设": assumption, "操作": operation,
    }


def _direct_item(source_hash: str, paragraph: int, start: int, end: int, old: str, new: str, text: str) -> dict[str, Any]:
    return {
        "位置": f"段落{paragraph}，字符{start + 1}-{end}", "段落": paragraph,
        "原文预览": text[max(0, start - 24):min(len(text), end + 24)],
        "旧值": old, "新值": new, "操作": _operation(source_hash, paragraph, start, end, old, new, "用户提供的直接更新"),
    }


def _series(table: _Table, label: str, replacements: dict[tuple[int, int, int], str]) -> dict[str, tuple[Decimal, Decimal]]:
    result = {}
    for year in sorted(set(table.years.values())):
        cell = _cell_at(table, label, year)
        if cell is None:
            continue
        old = decimal_value(cell.text)
        new_text = replacements.get((cell.table, cell.row, cell.column), cell.text)
        new = decimal_value(new_text)
        if old is not None and new is not None:
            result[year] = (old, new)
    return result


def _decreasing(values: list[Decimal]) -> bool:
    return len(values) >= 2 and all(current < previous for previous, current in zip(values, values[1:]))


def _increasing(values: list[Decimal]) -> bool:
    return len(values) >= 2 and all(current > previous for previous, current in zip(values, values[1:]))


def _trend_text(phrase: str, values: list[Decimal], subject: str) -> tuple[str, str, str]:
    if _decreasing(values):
        return "建议保留", phrase, f"{subject}仍为逐年下降：{', '.join(_percent(value) for value in values)}"
    if _increasing(values):
        replacement = phrase.replace("下滑", "上升").replace("下降", "上升")
        return "建议修改", replacement, f"更新后{subject}转为逐年上升"
    return "建议修改", re.sub("持续下滑|持续下降", "有所波动", phrase), f"更新后{subject}不再逐年下降"


def analyze_related_edits(source_path: str | Path, edits: list[dict[str, str]]) -> dict[str, Any]:
    source = Path(source_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Source document not found: {source}")
    if not edits:
        raise ValueError("At least one edit is required")
    document = DocxDocument(source)
    source_hash = sha256_file(source)
    tables, paragraph_cells = _tables(document)
    paragraphs = [_paragraph_visible_text(paragraph) for paragraph in document.paragraphs]
    direct: list[dict[str, Any]] = []
    errors = []
    targets: dict[str, dict[str, Any]] = {}

    def add_direct(item: dict[str, Any]) -> None:
        operation = item["操作"]
        target = operation["target"]
        previous = targets.get(target)
        if previous and previous["new_value"] != operation["new_value"]:
            raise ValueError(f"同一坐标存在冲突更新：{target}")
        if previous:
            return
        targets[target] = operation
        direct.append(item)

    for edit_index, edit in enumerate(edits):
        old = str(edit.get("old_value", "")).strip()
        new = str(edit.get("new_value", "")).strip()
        if not old or not new:
            raise ValueError("Every edit requires nonempty old_value and new_value")
        expected = decimal_value(old) if re.fullmatch(r"[+\-]?(?:\d[\d,]*)(?:\.\d+)?", old) else None
        found = 0
        if expected is not None:
            for paragraph, text in enumerate(paragraphs, 1):
                for start, end, actual in _numeric_spans(text, expected):
                    add_direct(_direct_item(source_hash, paragraph, start, end, actual, new, text))
                    found += 1
        else:
            located = locate_range_edits(source, [{"old_value": old, "new_value": new}], "all")
            for match in located["matches"]:
                item = _direct_item(source_hash, match["paragraph"], match["start"], match["end"], old, new, paragraphs[match["paragraph"] - 1])
                item["操作"]["evidence"] = "用户提供的直接更新"
                add_direct(item)
                found += 1
        if not found:
            errors.append({"修改项": edit_index + 1, "旧值": old, "错误": "旧值未找到"})

    contexts = []
    for item in direct:
        location = paragraph_cells.get(item["段落"])
        if not location or location[0] is None:
            continue
        table, row, column = location
        if row < table.data_start or column >= len(table.cells[row]):
            continue
        cell = table.cells[row][column]
        label = table.label(row)
        year = table.years.get(column)
        metric = table.metrics.get(column)
        if not year:
            continue
        normalized = normalize_label(label)
        item.update({**_cell_location(cell), "报告期": year, "科目": label, "位置": f"表格{table.index} 第{row + 1}行第{column + 1}列"})
        is_revenue = normalized in _REVENUE_LABELS or (metric == "收入" and normalized not in _TOTAL_LABELS)
        if is_revenue:
            context = {"table": table, "cell": cell, "label": label, "year": year, "metric": metric, "item": item}
            contexts.append(context)

    derived: list[dict[str, Any]] = []
    derived_targets = set(targets)

    def add_derived(item: dict[str, Any] | None) -> None:
        if item is None:
            return
        target = item["操作"]["target"]
        if target in derived_targets:
            return
        derived_targets.add(target)
        derived.append(item)

    grouped: dict[tuple[int, str, str | None], list[dict[str, Any]]] = {}
    for context in contexts:
        table = context["table"]
        if context["metric"] == "收入":
            key = (table.index, context["year"], context["metric"])
            grouped.setdefault(key, []).append(context)
    for (_, year, metric), group in grouped.items():
        table = group[0]["table"]
        total = _cell_at(table, "合计", year, metric) or _cell_at(table, "总计", year, metric)
        if total is None:
            continue
        old_total = decimal_value(total.text)
        deltas = [decimal_value(item["item"]["新值"]) - decimal_value(item["item"]["旧值"]) for item in group]
        if old_total is not None and all(value is not None for value in deltas):
            new_total = old_total + sum(deltas, Decimal(0))
            formula = f"原合计{total.text}+本表各板块收入变动{sum(deltas, Decimal(0))}"
            add_derived(_derived_item(source_hash, total, _money(new_total), "合计", formula, "仅汇总本表已确认的收入变动"))
            total_label = "合计" if _cell_at(table, "合计", year, metric) else "总计"
            cost_cells = []
            for candidate in tables:
                found = _cell_at(candidate, total_label, year, "成本")
                if found is not None:
                    cost_cells.append(found)
            if len(cost_cells) == 1 and new_total:
                cost = decimal_value(cost_cells[0].text)
                if cost is not None:
                    margin_formula = f"({_money(new_total)}-{_money(cost)})/{_money(new_total)}×100%"
                    for candidate in tables:
                        margin = _cell_at(candidate, total_label, year, "毛利率")
                        if margin is not None:
                            add_derived(_derived_item(source_hash, margin, _percent((new_total - cost) / new_total * 100), "合计毛利率", margin_formula, "合计成本保持原值"))

    accounting: list[dict[str, Any]] = []
    replacements: dict[tuple[int, int, int], str] = {}
    for item in direct:
        location = paragraph_cells.get(item["段落"])
        if location and location[0] is not None:
            table, row, column = location
            replacements[(table.index, row, column)] = item["新值"]

    for context in contexts:
        table, cell, label, year = context["table"], context["cell"], context["label"], context["year"]
        old_revenue = decimal_value(context["item"]["旧值"])
        new_revenue = decimal_value(context["item"]["新值"])
        if old_revenue in (None, Decimal(0)) or new_revenue is None:
            continue
        normalized = normalize_label(label)
        if context["metric"] == "收入":
            cost_cells = []
            for candidate in tables:
                found = _cell_at(candidate, label, year, "成本")
                if found is not None:
                    cost_cells.append(found)
            if len(cost_cells) == 1:
                cost = decimal_value(cost_cells[0].text)
                if cost is not None:
                    formula = f"({new_revenue}-{cost})/{new_revenue}×100%"
                    for candidate in tables:
                        margin = _cell_at(candidate, label, year, "毛利率")
                        if margin is not None:
                            add_derived(_derived_item(source_hash, margin, _percent((new_revenue - cost) / new_revenue * 100), f"{label}毛利率", formula, "主营业务成本保持原值"))
        if normalized not in _REVENUE_LABELS:
            continue
        cost_cell = _cell_at(table, "主营业务成本", year) or _cell_at(table, "营业成本", year)
        net_cell = _cell_at(table, "净利润", year)
        cost = decimal_value(cost_cell.text) if cost_cell else None
        net = decimal_value(net_cell.text) if net_cell else None
        for candidate in tables:
            if not _belongs_to_statement(tables, candidate, table):
                continue
            if cost is not None:
                for margin_label in _GROSS_MARGIN_LABELS:
                    margin = _cell_at(candidate, margin_label, year)
                    if margin is not None:
                        formula = f"({_money(new_revenue)}-{_money(cost)})/{_money(new_revenue)}×100%"
                        add_derived(_derived_item(source_hash, margin, _percent((new_revenue - cost) / new_revenue * 100), margin_label, formula, "营业成本保持原值"))
            if net is not None:
                for margin_label in _NET_MARGIN_LABELS:
                    margin = _cell_at(candidate, margin_label, year)
                    if margin is not None:
                        formula = f"{_money(net)}/{_money(new_revenue)}×100%"
                        add_derived(_derived_item(source_hash, margin, _percent(net / new_revenue * 100), margin_label, formula, "净利润保持原值；若同步调整净利润，需重新计算"))
        delta = new_revenue - old_revenue
        for profit_label in ("营业利润", "利润总额", "净利润"):
            profit = _cell_at(table, profit_label, year)
            old_profit = decimal_value(profit.text) if profit else None
            if profit is None or old_profit is None:
                continue
            candidate_value = _money(old_profit + delta)
            accounting.append({
                "位置": f"表格{table.index} 第{profit.row + 1}行第{profit.column + 1}列",
                **_cell_location(profit), "科目": profit_label, "报告期": year,
                "原值": profit.text, "候选值": candidate_value,
                "计算依据": f"{profit.text}+收入变动{_money(delta)}",
                "假设": "成本、费用及所得税等其他利润表项目保持原值",
                "处理要求": "确认是否同步调整利润后方可生成坐标任务",
            })
        for candidate in tables:
            if not _belongs_to_statement(tables, candidate, table):
                continue
            for ratio_label in ("资产收益率", "净资产收益率"):
                ratio = _cell_at(candidate, ratio_label, year)
                if ratio is not None:
                    accounting.append({
                        "位置": f"表格{candidate.index} 第{ratio.row + 1}行第{ratio.column + 1}列",
                        **_cell_location(ratio), "科目": ratio_label, "报告期": year,
                        "原值": ratio.text, "候选值": None,
                        "计算依据": "该指标受净利润是否同步调整影响",
                        "假设": "需先确认净利润口径", "处理要求": "不自动生成修改",
                    })

    narrative: list[dict[str, Any]] = []
    statement = next((context for context in contexts if normalize_label(context["label"]) in _REVENUE_LABELS), None)
    revenue_series: dict[str, tuple[Decimal, Decimal]] = {}
    gross_series: dict[str, tuple[Decimal, Decimal]] = {}
    net_series: dict[str, tuple[Decimal, Decimal]] = {}
    if statement:
        table = statement["table"]
        revenue_series = _series(table, statement["label"], replacements)
        cost_label = "主营业务成本" if _cell_at(table, "主营业务成本", statement["year"]) else "营业成本"
        cost_series = _series(table, cost_label, replacements)
        net_series_values = _series(table, "净利润", replacements)
        for period, (old_revenue, new_revenue) in revenue_series.items():
            if period in cost_series and old_revenue and new_revenue:
                old_cost, new_cost = cost_series[period]
                gross_series[period] = ((old_revenue - old_cost) / old_revenue * 100, (new_revenue - new_cost) / new_revenue * 100)
            if period in net_series_values and old_revenue and new_revenue:
                old_net, new_net = net_series_values[period]
                net_series[period] = (old_net / old_revenue * 100, new_net / new_revenue * 100)

    table_paragraphs = set(paragraph_cells)
    for paragraph_index, text in enumerate(paragraphs, 1):
        if paragraph_index in table_paragraphs or not clean_text(text):
            continue
        entry = None
        if "毛利率持续下滑" in text and gross_series:
            values = [new for _, new in gross_series.values()]
            action, replacement, reason = _trend_text("毛利率持续下滑", values, "毛利率")
            entry = (action, "毛利率持续下滑", replacement, reason)
        elif "净利润率" in text and "下降" in text and net_series:
            values = [new for _, new in net_series.values()]
            latest_year = next(reversed(net_series))
            old_percent = _percent(net_series[latest_year][0])
            new_percent = _percent(net_series[latest_year][1])
            if old_percent != new_percent and old_percent in text:
                entry = ("建议修改", old_percent, new_percent, f"净利润率下降趋势仍然成立，但{latest_year}年度列示数值需同步调整")
            else:
                action, replacement, reason = _trend_text("净利润率呈现下降", values, "净利润率")
                if "净利润率呈现下降" not in text:
                    replacement = text
                    action = "建议保留" if _decreasing(values) else "需人工复核"
                entry = (action, text, replacement, reason)
        elif "营收相对有所提高" in text and len(revenue_series) >= 2:
            values = [new for _, new in revenue_series.values()]
            action = "建议保留" if values[-1] > values[-2] else "建议修改"
            entry = (action, "营收相对有所提高", "营收相对有所提高" if action == "建议保留" else "营收同比有所下降", f"2025年度收入较上年度{'增加' if values[-1] > values[-2] else '减少'}")
        elif "业务规模" in text and "近年来有一定幅度下降" in text and len(revenue_series) >= 2:
            values = [new for _, new in revenue_series.values()]
            if values[-1] > values[0]:
                entry = ("建议修改", "近年来有一定幅度下降", "报告期内有所波动，2025年度明显回升", "更新后2025年度收入高于报告期首年，原趋势表述不准确")
            else:
                entry = ("建议保留", "近年来有一定幅度下降", "近年来有一定幅度下降", "更新后报告期收入总体下降趋势仍然成立")
        if entry:
            action, old_text, suggestion, reason = entry
            item = {"位置": f"段落{paragraph_index}", "段落": paragraph_index, "原文": old_text, "建议修改": suggestion, "结论": action, "原因": reason}
            if action == "建议修改" and old_text != suggestion:
                start = text.find(old_text)
                if start >= 0:
                    item["操作"] = _operation(source_hash, paragraph_index, start, start + len(old_text), old_text, suggestion, "关联中文事实表述检查")
            narrative.append(item)

    direct.sort(key=lambda item: item["段落"], reverse=True)
    derived.sort(key=lambda item: item["操作"]["target"], reverse=True)
    return {
        "源文件": str(source), "源文件SHA256": source_hash,
        "状态": "待确认" if direct or derived or accounting or narrative else "无匹配",
        "直接更新": direct, "派生更新": derived, "待确认会计影响": accounting,
        "中文表述检查": narrative,
        "中文表述结论": "请逐项查看建议" if narrative else "本次数据更新未识别到受影响的中文事实表述",
        "错误": errors, "确认门槛": "直接更新、派生更新、会计影响和文字建议须分别确认；本命令不修改文件",
        "可提交": False,
    }
