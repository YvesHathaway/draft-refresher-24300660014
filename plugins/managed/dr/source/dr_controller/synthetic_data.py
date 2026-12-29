from __future__ import annotations

import json
import random
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PARTICIPANT_ROLES = [
    "原始权益人", "实际融资人", "资产服务机构", "增信机构", "计划管理人", "销售机构",
    "托管银行", "监管银行", "法律顾问", "会计师事务所", "评级机构",
]
FINANCIAL_METRICS = [
    "资产总额", "负债总额", "所有者权益", "货币资金", "应收账款", "营业收入",
    "净利润", "经营活动现金流净额", "资产负债率",
]
PROJECT_METRICS = [
    "专项计划名称", "报告基准日", "报告期间", "文稿日期", "发行规模", "优先级占比",
    "优先级票面利率", "产品期限", "债项评级", "资产池本金", "预测现金流",
    "现金流覆盖倍数", "归集频率", "托管费率",
]
ASSET_TYPES = ["供水收费收益权", "应收账款债权", "融资租赁债权"]
MONEY_METRICS = {"发行规模", "资产池本金", "预测现金流"}
PERCENT_METRICS = {"优先级占比", "优先级票面利率", "托管费率"}

_CITIES = ["辰川", "澜浦", "望汐", "青屿", "昭宁", "云汀", "临溯", "星渚", "澄海", "远川"]
_BRANDS = ["启澜", "澄岳", "承樾", "汇汐", "远汀", "泽桁", "澜序", "青朔", "屿禾", "昭泓"]
_MANAGER_NAMES = ["泓岳", "衡昭", "澜锋", "峥铭", "澄远", "屿辰"]
_BANK_NAMES = ["澜海", "辰联合", "澄润", "屿港", "泓安", "远汐"]
_LAW_NAMES = ["衡昭", "澄允", "澜衡", "昭昀", "泓叙"]
_ACCOUNTING_NAMES = ["澄明", "泓鉴", "远衡", "昭信", "澜正"]
_RATING_NAMES = ["远岱", "澄序", "衡澜", "昭岳", "泓辰"]


def _money(value: Decimal | float | int) -> str:
    number = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{number:,.2f}"


def _percent(value: Decimal | float | int) -> str:
    number = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{number:.2f}%"


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", "").replace("%", "").replace("倍", ""))


def _party(role: str, rng: random.Random, identity: dict[str, str] | None = None) -> str:
    if role in {"原始权益人", "实际融资人", "资产服务机构", "增信机构"} and identity:
        city = identity["city"]
        brand = identity["brand"]
        if role in {"原始权益人", "实际融资人"}:
            return f"{city}{brand}产业发展有限公司"
        if role == "资产服务机构":
            return f"{city}{brand}资产运营有限公司"
        return f"{city}{brand}控股集团有限公司"
    if role in {"计划管理人", "销售机构"}:
        return f"{rng.choice(_MANAGER_NAMES)}证券股份有限公司"
    if role in {"托管银行", "监管银行"}:
        return f"{rng.choice(_BANK_NAMES)}银行股份有限公司"
    if role == "法律顾问":
        return f"{rng.choice(_LAW_NAMES)}律师事务所"
    if role == "会计师事务所":
        return f"{rng.choice(_ACCOUNTING_NAMES)}会计师事务所（特殊普通合伙）"
    if role == "评级机构":
        return f"{rng.choice(_RATING_NAMES)}信用评级有限公司"
    raise ValueError(f"未知参与方角色：{role}")


def make_participants(rng: random.Random) -> dict[str, str]:
    identity = {"city": rng.choice(_CITIES), "brand": rng.choice(_BRANDS)}
    result = {role: _party(role, rng, identity) for role in PARTICIPANT_ROLES}
    result["实际融资人"] = result["原始权益人"]
    result["销售机构"] = result["计划管理人"]
    return result


def make_project(rng: random.Random, participants: dict[str, str], asset_type: str, year: int, updated: bool = False) -> dict[str, str]:
    issuer = participants["原始权益人"]
    short_name = issuer.removesuffix("产业发展有限公司")
    issue_size = Decimal(rng.randrange(60_000, 260_000, 5_000))
    pool_principal = issue_size * Decimal(rng.randrange(106, 131)) / Decimal(100)
    expected_cashflow = pool_principal * Decimal(rng.randrange(108, 141)) / Decimal(100)
    period_end = f"{year}年12月31日" if updated else f"{year}年9月30日"
    period = f"{year}年度" if updated else f"{year}年1—9月"
    draft_date = f"{year + 1}年1月15日" if updated else f"{year}年10月20日"
    return {
        "专项计划名称": f"{short_name}{asset_type}资产支持专项计划",
        "报告基准日": period_end,
        "报告期间": period,
        "文稿日期": draft_date,
        "发行规模": _money(issue_size),
        "优先级占比": rng.choice(["90.00%", "95.00%"]),
        "优先级票面利率": _percent(Decimal(rng.randrange(210, 381)) / Decimal(100)),
        "产品期限": rng.choice(["2年", "3年", "5年"]),
        "债项评级": rng.choice(["AAA", "AA+"]),
        "资产池本金": _money(pool_principal),
        "预测现金流": _money(expected_cashflow),
        "现金流覆盖倍数": f"{(expected_cashflow / issue_size).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}倍",
        "归集频率": "按季",
        "托管费率": rng.choice(["0.01%", "0.02%"]),
    }


def make_financials(rng: random.Random, updated: bool = False, old: dict[str, str] | None = None) -> dict[str, str]:
    if old is None:
        assets = Decimal(rng.randrange(500_000, 1_600_000, 10_000))
        liabilities = assets * Decimal(rng.randrange(42, 69)) / Decimal(100)
        revenue = Decimal(rng.randrange(70_000, 260_000, 5_000))
        profit = Decimal(rng.randrange(6_000, 42_000, 1_000))
        cash = assets * Decimal(rng.randrange(5, 14)) / Decimal(100)
        receivables = assets * Decimal(rng.randrange(9, 27)) / Decimal(100)
        operating_cashflow = Decimal(rng.randrange(-8_000, 32_000, 1_000))
    else:
        old_assets = _decimal(old["资产总额"])
        assets = old_assets * Decimal(rng.randrange(98, 113)) / Decimal(100)
        liabilities = assets * Decimal(rng.randrange(43, 70)) / Decimal(100)
        revenue = _decimal(old["营业收入"]) * Decimal(rng.randrange(121, 146)) / Decimal(100)
        profit = _decimal(old["净利润"]) * Decimal(rng.randrange(116, 141)) / Decimal(100)
        cash = _decimal(old["货币资金"]) * Decimal(rng.randrange(88, 119)) / Decimal(100)
        receivables = _decimal(old["应收账款"]) * Decimal(rng.randrange(91, 125)) / Decimal(100)
        operating_cashflow = _decimal(old["经营活动现金流净额"]) + Decimal(rng.randrange(-3_000, 15_000, 500))
    assets = assets.quantize(Decimal("0.01"))
    liabilities = liabilities.quantize(Decimal("0.01"))
    equity = assets - liabilities
    return {
        "资产总额": _money(assets),
        "负债总额": _money(liabilities),
        "所有者权益": _money(equity),
        "货币资金": _money(cash),
        "应收账款": _money(receivables),
        "营业收入": _money(revenue),
        "净利润": _money(profit),
        "经营活动现金流净额": _money(operating_cashflow),
        "资产负债率": _percent(liabilities / assets * Decimal(100)),
    }


def update_scenario(old: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    participants = dict(old["participants"])
    changed_roles = rng.sample(["托管银行", "监管银行", "法律顾问", "会计师事务所", "评级机构"], 2)
    for role in changed_roles:
        replacement = _party(role, rng)
        while replacement == participants[role]:
            replacement = _party(role, rng)
        participants[role] = replacement
    year = int(old["project"]["报告基准日"][:4])
    project = make_project(rng, participants, old["asset_type"], year, updated=True)
    for key in ("专项计划名称", "优先级占比", "产品期限", "债项评级", "归集频率", "托管费率"):
        project[key] = old["project"][key]
    financials = make_financials(rng, updated=True, old=old["financials"])
    return {"participants": participants, "project": project, "financials": financials}


def generate_case_data(case_id: str, seed: int, asset_type: str | None = None) -> dict[str, Any]:
    rng = random.Random(seed)
    selected_asset = asset_type or rng.choice(ASSET_TYPES)
    if selected_asset not in ASSET_TYPES:
        raise ValueError(f"不支持的基础资产类型：{selected_asset}")
    year = rng.choice([2024, 2025])
    participants = make_participants(rng)
    old = {
        "asset_type": selected_asset,
        "participants": participants,
        "project": make_project(rng, participants, selected_asset, year),
        "financials": make_financials(rng),
    }
    new = update_scenario(old, rng)
    return {
        "schema_version": 1,
        "case_id": case_id,
        "seed": seed,
        "asset_type": selected_asset,
        "title": f"{old['project']['专项计划名称']}（{case_id}）",
        "data_notice": "全部参与方名称、财务数据和项目数据均为随机生成的虚构信息，仅用于软件测试。",
        "old": old,
        "new": new,
    }


def _changed(old: str, new: str) -> str:
    return "变更" if old != new else "未变化"


def write_data_preview(case: dict[str, Any], path: str | Path) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# {case['title']}：新数据预览", "",
        f"> {case['data_notice']}", "",
        f"- 案例编号：`{case['case_id']}`",
        f"- 随机种子：`{case['seed']}`",
        f"- 基础资产：{case['asset_type']}",
        "- 使用顺序：先核对本页的旧值和新值，再刷整套材料。", "",
        "## 参与方", "",
        "| 角色 | 旧稿 | 新数据 | 状态 |", "|---|---|---|---|",
    ]
    for role in PARTICIPANT_ROLES:
        old = case["old"]["participants"][role]
        new = case["new"]["participants"][role]
        lines.append(f"| {role} | {old} | {new} | {_changed(old, new)} |")
    for title, metrics, section in (("财务数据", FINANCIAL_METRICS, "financials"), ("项目数据", PROJECT_METRICS, "project")):
        lines.extend(["", f"## {title}", "", "| 指标 | 旧稿 | 新数据 | 状态 |", "|---|---:|---:|---|"])
        for metric in metrics:
            old = case["old"][section][metric]
            new = case["new"][section][metric]
            unit = " 万元" if (metric in MONEY_METRICS or (section == "financials" and metric != "资产负债率")) and old != "未单列" else ""
            lines.append(f"| {metric} | {old}{unit} | {new}{unit} | {_changed(old, new)} |")
    if case.get("完整更新映射"):
        lines.extend(["", f"完整更新映射共 **{len(case['完整更新映射'])}** 项，全部旧值和新值可在 Excel 的“完整更新映射”工作表中筛选查看。"])
    lines.extend(["", "## 文件更新范围", "", "计划说明书、标准条款、监管协议、托管协议、尽调报告将分别生成带修订记录的更新版，原始旧稿保持不变。", ""])
    output.write_text("\n".join(lines), encoding="utf-8")
    return output


def write_data_workbook(case: dict[str, Any], path: str | Path) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    header_fill = PatternFill("solid", fgColor="1F4E78")
    changed_fill = PatternFill("solid", fgColor="FFF2CC")
    header_font = Font(color="FFFFFF", bold=True)
    sheets = [
        ("参与方", PARTICIPANT_ROLES, "participants"),
        ("财务数据", FINANCIAL_METRICS, "financials"),
        ("项目数据", PROJECT_METRICS, "project"),
    ]
    for sheet_index, (title, metrics, section) in enumerate(sheets):
        sheet = workbook.active if sheet_index == 0 else workbook.create_sheet()
        sheet.title = title
        sheet.append(["指标或角色", "旧稿", "新数据", "状态", "单位"])
        for metric in metrics:
            old = case["old"][section][metric]
            new = case["new"][section][metric]
            unit = "万元" if (metric in MONEY_METRICS or (section == "financials" and metric != "资产负债率")) and old != "未单列" else ""
            sheet.append([metric, old, new, _changed(old, new), unit])
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        for row in sheet.iter_rows(min_row=2):
            if row[3].value == "变更":
                for cell in row:
                    cell.fill = changed_fill
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        widths = [24, 42, 42, 12, 10]
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
    updates = case.get("完整更新映射", [])
    if updates:
        detail = workbook.create_sheet("完整更新映射")
        detail.append(["数据类别", "旧稿值", "新数据值"])
        for update in updates:
            detail.append([update["category"], update["old"], update["new"]])
        detail.freeze_panes = "A2"
        detail.auto_filter.ref = detail.dimensions
        for cell in detail[1]:
            cell.fill = header_fill
            cell.font = header_font
        detail.column_dimensions["A"].width = 28
        detail.column_dimensions["B"].width = 42
        detail.column_dimensions["C"].width = 42
        for row in detail.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
    guide = workbook.create_sheet("使用说明")
    guide_rows = [
        ["项目", "说明"],
        ["数据性质", case["data_notice"]],
        ["随机种子", case["seed"]],
        ["基础资产", case["asset_type"]],
        ["使用顺序", "先查看参与方、财务数据和项目数据，再刷整套材料。"],
        ["成果形式", "每份旧稿生成一个带 Word 原生修订记录的更新版，旧稿保持不变。"],
    ]
    for row in guide_rows:
        guide.append(row)
    for cell in guide[1]:
        cell.fill = header_fill
        cell.font = header_font
    guide.column_dimensions["A"].width = 20
    guide.column_dimensions["B"].width = 100
    for row in guide.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    workbook.save(output)
    return output


def write_case_data(case: dict[str, Any], case_directory: str | Path) -> dict[str, str]:
    directory = Path(case_directory)
    data_directory = directory / "新数据"
    data_directory.mkdir(parents=True, exist_ok=True)
    json_path = data_directory / "更新数据.json"
    json_path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    preview = write_data_preview(case, data_directory / "更新数据预览.md")
    workbook = write_data_workbook(case, data_directory / "更新数据.xlsx")
    return {"json": str(json_path), "preview": str(preview), "workbook": str(workbook)}
