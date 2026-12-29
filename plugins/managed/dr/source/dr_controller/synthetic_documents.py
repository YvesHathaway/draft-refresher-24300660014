from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .documents import DocxDocument
from .synthetic_data import (
    ASSET_TYPES,
    FINANCIAL_METRICS,
    MONEY_METRICS,
    PARTICIPANT_ROLES,
    PROJECT_METRICS,
    generate_case_data,
    write_case_data,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
FAMILIES = ["计划说明书", "标准条款", "监管协议", "托管协议", "尽调报告"]
FILE_PREFIX = {"计划说明书": "01", "标准条款": "02", "监管协议": "03", "托管协议": "04", "尽调报告": "05"}
TEMPLATE_PATTERNS = {
    "计划说明书": "*专项计划说明书-清洁版.docx",
    "标准条款": "*标准条款-清洁版.docx",
    "监管协议": "*资金监管协议-清洁版.docx",
    "托管协议": "*托管协议-清洁版.docx",
    "尽调报告": "*尽调报告*.docx",
}


def _element(parent: ET.Element, tag: str, attributes: dict[str, str] | None = None, text: str | None = None) -> ET.Element:
    element = ET.SubElement(parent, W + tag)
    for key, value in (attributes or {}).items():
        element.set(W + key, value)
    if text is not None:
        element.text = text
    return element


def _run(parent: ET.Element, text: str, size: int = 21, bold: bool = False, color: str = "000000") -> ET.Element:
    run = _element(parent, "r")
    properties = _element(run, "rPr")
    fonts = _element(properties, "rFonts")
    fonts.set(W + "ascii", "Arial")
    fonts.set(W + "hAnsi", "Arial")
    fonts.set(W + "eastAsia", "宋体")
    if bold:
        _element(properties, "b")
        _element(properties, "bCs")
    _element(properties, "color", {"val": color})
    _element(properties, "sz", {"val": str(size)})
    _element(properties, "szCs", {"val": str(size)})
    node = _element(run, "t", text=text)
    if text != text.strip() or "  " in text:
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return run


def _paragraph(body: ET.Element, text: str, kind: str = "normal") -> ET.Element:
    paragraph = _element(body, "p")
    properties = _element(paragraph, "pPr")
    spacing = _element(properties, "spacing")
    spacing.set(W + "after", "120")
    spacing.set(W + "line", "360")
    spacing.set(W + "lineRule", "auto")
    if kind in {"title", "subtitle"}:
        _element(properties, "jc", {"val": "center"})
        _run(paragraph, text, 36 if kind == "title" else 28, True, "17365D")
    elif kind == "notice":
        _element(properties, "jc", {"val": "center"})
        _run(paragraph, text, 20, True, "C00000")
    elif kind == "heading":
        _element(properties, "keepNext")
        _run(paragraph, text, 26, True, "17365D")
    else:
        _element(properties, "ind", {"firstLineChars": "200"})
        _element(properties, "jc", {"val": "both"})
        _run(paragraph, text)
    return paragraph


def _cell(table_row: ET.Element, text: str, header: bool = False) -> None:
    cell = _element(table_row, "tc")
    properties = _element(cell, "tcPr")
    if header:
        _element(properties, "shd", {"val": "clear", "fill": "D9EAF7"})
    paragraph = _element(cell, "p")
    _run(paragraph, text, 19, header)


def _table(body: ET.Element, rows: list[list[str]]) -> ET.Element:
    table = _element(body, "tbl")
    properties = _element(table, "tblPr")
    _element(properties, "tblW", {"w": "0", "type": "auto"})
    borders = _element(properties, "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _element(properties, edge, {"val": "single", "sz": "4", "color": "7F8C8D"})
    _element(table, "tblLook", {"val": "04A0"})
    column_count = max(len(row) for row in rows)
    grid = _element(table, "tblGrid")
    for _ in range(column_count):
        _element(grid, "gridCol", {"w": str(9000 // column_count)})
    for row_index, values in enumerate(rows):
        row = _element(table, "tr")
        for value in values:
            _cell(row, str(value), row_index == 0)
    _paragraph(body, "")
    return table


def _participants_table(case: dict[str, Any]) -> list[list[str]]:
    rows = [["角色", "参与方（全部虚构）"]]
    for role in PARTICIPANT_ROLES:
        rows.append([role, case["old"]["participants"][role]])
    return rows


def _project_table(case: dict[str, Any], metrics: Iterable[str]) -> list[list[str]]:
    rows = [["项目", "演示数据"]]
    for metric in metrics:
        value = case["old"]["project"][metric]
        unit = " 万元" if metric in MONEY_METRICS else ""
        rows.append([metric, value + unit])
    return rows


def _financial_table(case: dict[str, Any]) -> list[list[str]]:
    rows = [["指标", case["old"]["project"]["报告期间"], "单位"]]
    for metric in FINANCIAL_METRICS:
        unit = "%" if metric == "资产负债率" else "万元"
        rows.append([metric, case["old"]["financials"][metric], unit])
    return rows


def _common_cover(case: dict[str, Any], family: str) -> list[tuple[str, Any]]:
    project = case["old"]["project"]
    return [
        ("title", project["专项计划名称"]),
        ("subtitle", family if family != "监管协议" else "资金监管协议"),
        ("notice", "虚构数据演示旧稿｜任何名称、金额与日期均不对应真实项目"),
        ("normal", f"原始权益人：{case['old']['participants']['原始权益人']}"),
        ("normal", f"计划管理人：{case['old']['participants']['计划管理人']}"),
        ("normal", f"报告基准日：{project['报告基准日']}"),
        ("normal", f"文稿日期：{project['文稿日期']}"),
    ]


def _plan_blocks(case: dict[str, Any]) -> list[tuple[str, Any]]:
    old = case["old"]
    project = old["project"]
    return _common_cover(case, "计划说明书") + [
        ("heading", "重要提示"),
        ("normal", "本说明书仅用于演示定期财务报告更新流程，不构成任何证券发行文件、投资建议或收益承诺。测试者应核对虚构的新数据后再执行更新。"),
        ("heading", "释义"),
        ("table", [["术语", "定义"], ["专项计划", project["专项计划名称"]], ["基础资产", case["asset_type"]], ["原始权益人", old["participants"]["原始权益人"]], ["管理人", old["participants"]["计划管理人"]]]),
        ("heading", "第一章 当事人的权利和义务"),
        ("table", _participants_table(case)),
        ("normal", f"原始权益人依法转让{case['asset_type']}，资产服务机构负责回收款归集，托管银行与监管银行分别依约履行保管和监管职责。"),
        ("heading", "第二章 资产支持证券基本情况"),
        ("table", _project_table(case, ["发行规模", "优先级占比", "优先级票面利率", "产品期限", "债项评级", "归集频率"])),
        ("heading", "第三章 专项计划交易结构及相关方简介"),
        ("normal", f"管理人设立{project['专项计划名称']}，投资者以认购资金取得资产支持证券，专项计划以{case['asset_type']}产生的现金流作为重要偿付来源。"),
        ("heading", "第四章 原始权益人主要财务情况"),
        ("normal", f"以下数据为{project['报告期间']}的虚构演示数据，报告基准日为{project['报告基准日']}。"),
        ("table", _financial_table(case)),
        ("heading", "第五章 基础资产情况及现金流预测分析"),
        ("table", _project_table(case, ["资产池本金", "预测现金流", "现金流覆盖倍数"])),
        ("normal", "基础资产应当权属清晰、可特定化并可依法转让，现金流金额、付款时间和归集路径应当明确。以上项目参数仅用于验证更新功能。"),
        ("heading", "第六章 专项计划现金流归集、投资及分配"),
        ("normal", f"资产服务机构按{project['归集频率']}归集回收款至监管账户，经核对后划转至托管账户，再由{old['participants']['托管银行']}按照有效指令办理分配。"),
        ("heading", "风险揭示与防范措施"),
        ("normal", "演示风险包括基础资产现金流波动、参与方履约、数据口径不一致及文档更新遗漏。测试过程中应同时检查修订记录、数据来源和跨文件一致性。"),
    ]


def _terms_blocks(case: dict[str, Any]) -> list[tuple[str, Any]]:
    project = case["old"]["project"]
    return _common_cover(case, "标准条款") + [
        ("heading", "第一条 定义"),
        ("table", [["术语", "约定"], ["专项计划", project["专项计划名称"]], ["基础资产", case["asset_type"]], ["托管人", case["old"]["participants"]["托管银行"]], ["监管银行", case["old"]["participants"]["监管银行"]]]),
        ("heading", "第二条 当事人"),
        ("table", _participants_table(case)),
        ("heading", "第三条 认购资金"),
        ("normal", f"资产支持证券发行规模为{project['发行规模']}万元，优先级占比为{project['优先级占比']}。认购资金应按管理人发布的缴款通知划入指定账户。"),
        ("heading", "第四条 专项计划"),
        ("normal", f"专项计划以{case['asset_type']}为基础资产，产品期限为{project['产品期限']}，债项评级为{project['债项评级']}。"),
        ("heading", "第五条 专项计划资金的运用和收益"),
        ("table", _project_table(case, ["资产池本金", "预测现金流", "现金流覆盖倍数", "优先级票面利率"])),
        ("heading", "第六条 资产支持证券"),
        ("normal", "资产支持证券的登记、转让和兑付安排依照适用规则及专项计划文件执行，本演示条款不构成实际交易约定。"),
        ("heading", "第七条 专项计划账户与分配"),
        ("normal", f"回收款按{project['归集频率']}归集。托管人依据约定核对资金并执行分配，报告基准日为{project['报告基准日']}。"),
        ("heading", "第八条 信息披露"),
        ("normal", f"管理人应根据{project['报告期间']}的更新数据编制演示披露材料，并保证五类文件中的参与方和数值一致。"),
        ("heading", "第九条 违约责任与其他"),
        ("normal", "当事人未履行演示文件约定的，应在测试记录中标记问题并复核相关更新分支。本条款仅用于功能验证。"),
    ]


def _regulatory_blocks(case: dict[str, Any]) -> list[tuple[str, Any]]:
    project = case["old"]["project"]
    participants = case["old"]["participants"]
    return _common_cover(case, "监管协议") + [
        ("heading", "第一条 协议当事人"),
        ("table", _participants_table(case)),
        ("normal", f"被监管人为{participants['原始权益人']}，管理人为{participants['计划管理人']}，监管银行为{participants['监管银行']}。"),
        ("heading", "第二条 监管账户与监管资金"),
        ("normal", f"监管资金来源于{case['asset_type']}回收款，资产池本金为{project['资产池本金']}万元，预测现金流为{project['预测现金流']}万元。"),
        ("heading", "第三条 资金归集与划转"),
        ("normal", f"资产服务机构按{project['归集频率']}将回收款划入监管账户，监管银行依据管理人、被监管人共同确认的指令办理划转。"),
        ("heading", "第四条 划款指令"),
        ("table", [["指令要素", "旧稿约定"], ["收款账户", f"{participants['托管银行']}开立的专项计划托管账户"], ["指令依据", project["专项计划名称"]], ["数据基准日", project["报告基准日"]]]),
        ("heading", "第五条 对账与报告"),
        ("normal", f"监管银行应就{project['报告期间']}的资金流入、划出和账户余额提供对账信息，文稿日期为{project['文稿日期']}。"),
        ("heading", "第六条 双方权利义务"),
        ("normal", "监管银行不对基础资产真实性或证券收益作出保证。管理人和被监管人应确保演示指令要素完整、签章形式符合测试要求。"),
        ("heading", "第七条 违约责任"),
        ("normal", "任何一方未按演示协议履行义务的，应在模拟问题清单中记录并整改。本条不涉及真实资金或真实账户。"),
        ("heading", "附件一 资金运用指令授权书（样本）"),
        ("table", [["项目", "样本内容"], ["项目名称", project["专项计划名称"]], ["授权机构", participants["原始权益人"]], ["复核机构", participants["计划管理人"]]]),
    ]


def _custody_blocks(case: dict[str, Any]) -> list[tuple[str, Any]]:
    project = case["old"]["project"]
    participants = case["old"]["participants"]
    return _common_cover(case, "托管协议") + [
        ("heading", "一、引言"),
        ("normal", f"{participants['计划管理人']}作为管理人，委托{participants['托管银行']}担任{project['专项计划名称']}的托管人。"),
        ("heading", "二、定义与协议当事人"),
        ("table", _participants_table(case)),
        ("heading", "三、托管人的委任"),
        ("normal", "托管人按照演示协议保管专项计划资金，审核指令形式要件，办理资金清算，并提供托管报告。"),
        ("heading", "四、专项计划资产保管"),
        ("table", _project_table(case, ["发行规模", "优先级占比", "产品期限", "归集频率", "托管费率"])),
        ("heading", "五、划款指令的发送、确认和执行"),
        ("normal", "管理人发送的演示划款指令应载明用途、金额、收款方和依据。托管人仅进行形式审核，不参与真实资金划拨。"),
        ("heading", "六、专项计划资金的运用及划拨"),
        ("normal", f"专项计划以{case['asset_type']}回收款作为现金流来源，预测现金流为{project['预测现金流']}万元，现金流覆盖倍数为{project['现金流覆盖倍数']}。"),
        ("heading", "七、会计核算和账户核对"),
        ("normal", f"管理人和托管人以{project['报告基准日']}为基准日核对演示账簿，确保{project['报告期间']}的数据更新同步。"),
        ("heading", "八、信息披露及托管报告"),
        ("normal", f"托管报告文稿日期为{project['文稿日期']}，报告内容仅覆盖虚构账户和虚构资金流水。"),
        ("heading", "九、托管费用"),
        ("normal", f"演示托管费率为{project['托管费率']}，不构成任何机构的实际报价。"),
        ("heading", "十、协议终止与违约责任"),
        ("normal", "协议终止或当事人更换时，应完成模拟账户核对和资料交接，并在测试记录中保留审批依据。"),
    ]


def _dd_blocks(case: dict[str, Any]) -> list[tuple[str, Any]]:
    old = case["old"]
    project = old["project"]
    return _common_cover(case, "尽调报告") + [
        ("heading", "一、项目概览"),
        ("table", _participants_table(case)),
        ("table", _project_table(case, ["发行规模", "优先级占比", "优先级票面利率", "产品期限", "债项评级"])),
        ("heading", "二、尽职调查范围与方法"),
        ("normal", "演示尽调程序包括参与方信息核对、财务数据分析、基础资产权属检查、现金流预测复核和交易文件交叉核对。所有底稿均为虚构。"),
        ("heading", "三、原始权益人基本情况"),
        ("normal", f"原始权益人为{old['participants']['原始权益人']}，实际融资人为{old['participants']['实际融资人']}，资产服务机构为{old['participants']['资产服务机构']}。"),
        ("heading", "四、原始权益人财务分析"),
        ("normal", f"本部分使用{project['报告期间']}的虚构财务数据，报告基准日为{project['报告基准日']}。"),
        ("table", _financial_table(case)),
        ("heading", "五、基础资产情况"),
        ("normal", f"基础资产类型为{case['asset_type']}。演示核查关注法律界定、权属、可转让性、现金流可预测性和资产可特定化。"),
        ("table", _project_table(case, ["资产池本金", "预测现金流", "现金流覆盖倍数", "归集频率"])),
        ("heading", "六、现金流预测与覆盖分析"),
        ("normal", "预测现金流仅用于测试更新计算和文档映射，不构成真实资产池预测或评级结论。测试者应核对预测现金流、发行规模和覆盖倍数之间的数据关系。"),
        ("heading", "七、主要中介机构核查"),
        ("normal", f"法律顾问为{old['participants']['法律顾问']}，会计师事务所为{old['participants']['会计师事务所']}，评级机构为{old['participants']['评级机构']}。"),
        ("heading", "八、主要风险与尽调结论"),
        ("normal", "演示结论以新数据核对、五类文件同步更新和修订记录完整为前提。文稿日期为" + project["文稿日期"] + "。"),
    ]


BLOCK_BUILDERS = {
    "计划说明书": _plan_blocks,
    "标准条款": _terms_blocks,
    "监管协议": _regulatory_blocks,
    "托管协议": _custody_blocks,
    "尽调报告": _dd_blocks,
}


def _document_xml(blocks: list[tuple[str, Any]]) -> bytes:
    root = ET.Element(W + "document")
    body = _element(root, "body")
    for kind, value in blocks:
        if kind == "table":
            _table(body, value)
        else:
            _paragraph(body, value, kind)
    section = _element(body, "sectPr")
    _element(section, "pgSz", {"w": "11906", "h": "16838"})
    margins = _element(section, "pgMar")
    for key, value in {"top": "1200", "right": "1200", "bottom": "1200", "left": "1200", "header": "600", "footer": "600"}.items():
        margins.set(W + key, value)
    ET.register_namespace("w", W_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _default_styles() -> bytes:
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="宋体"/><w:sz w:val="21"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>'''.encode("utf-8")


def _template_styles(template: Path | None) -> bytes:
    if template is None or not template.is_file():
        return _default_styles()
    try:
        with ZipFile(template) as archive:
            data = archive.read("word/styles.xml")
        text = data.decode("utf-8")
        if re.search(r"[\u4e00-\u9fa5A-Za-z0-9（）()·\-]{2,}(?:有限公司|律师事务所|会计师事务所)", text):
            return _default_styles()
        return data
    except (OSError, KeyError, UnicodeDecodeError):
        return _default_styles()


def _zip_info(name: str) -> ZipInfo:
    info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    return info


def _write_package(path: Path, document: bytes, styles: bytes, title: str) -> None:
    content_types = f'''<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>'''
    document_rels = '''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/></Relationships>'''
    settings = f'''<?xml version="1.0" encoding="UTF-8"?><w:settings xmlns:w="{W_NS}"><w:updateFields w:val="true"/></w:settings>'''
    core = f'''<?xml version="1.0" encoding="UTF-8"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:creator>DR虚构演示数据生成器</dc:creator><cp:lastModifiedBy>DR虚构演示数据生成器</cp:lastModifiedBy><dc:description>全部内容均为虚构测试数据</dc:description></cp:coreProperties>'''
    app = '''<?xml version="1.0" encoding="UTF-8"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Microsoft Office Word</Application><Company>虚构演示</Company></Properties>'''
    entries = {
        "[Content_Types].xml": content_types.encode("utf-8"),
        "_rels/.rels": root_rels.encode("utf-8"),
        "word/document.xml": document,
        "word/styles.xml": styles,
        "word/settings.xml": settings.encode("utf-8"),
        "word/_rels/document.xml.rels": document_rels.encode("utf-8"),
        "docProps/core.xml": core.encode("utf-8"),
        "docProps/app.xml": app.encode("utf-8"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(_zip_info(name), data)


def discover_templates(root: str | Path | None) -> dict[str, Path | None]:
    if root is None:
        return {family: None for family in FAMILIES}
    directory = Path(root)
    result = {}
    for family, pattern in TEMPLATE_PATTERNS.items():
        result[family] = next(iter(sorted(directory.glob(pattern))), None)
    return result


def create_old_documents(case: dict[str, Any], output_directory: str | Path, templates: dict[str, Path | None] | None = None) -> list[dict[str, Any]]:
    directory = Path(output_directory)
    templates = templates or discover_templates(None)
    documents = []
    for family in FAMILIES:
        filename = f"{FILE_PREFIX[family]}_{family}_旧稿.docx"
        path = directory / filename
        title = f"{case['old']['project']['专项计划名称']}{family}"
        _write_package(path, _document_xml(BLOCK_BUILDERS[family](case)), _template_styles(templates.get(family)), title)
        documents.append({"family": family, "filename": filename, "path": path})
    return documents


def validate_synthetic_docx(path: str | Path) -> list[str]:
    errors = []
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        for forbidden in ("word/comments.xml", "word/people.xml"):
            if forbidden in names:
                errors.append(f"包含非预期部件：{forbidden}")
        if any(name.startswith(("customXml/", "word/embeddings/", "word/media/")) for name in names):
            errors.append("包含非预期的嵌入内容")
        document = DocxDocument(path)
        text = "\n".join(document.paragraph_texts())
        core = archive.read("docProps/core.xml").decode("utf-8")
    if "虚构数据演示旧稿" not in text:
        errors.append("缺少虚构数据标识")
    if "DR虚构演示数据生成器" not in core:
        errors.append("文档元数据未去敏")
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    if any(not email.lower().endswith(".invalid") for email in emails):
        errors.append("包含电子邮箱")
    if re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", text):
        errors.append("包含手机号")
    if re.search(r"(?<!\d)\d{12,}(?!\d)", text):
        errors.append("包含疑似账号的长数字")
    return errors


def build_update_plan(case: dict[str, Any], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    plan = []
    fields = []
    for section, metrics in (("participants", PARTICIPANT_ROLES), ("financials", FINANCIAL_METRICS), ("project", PROJECT_METRICS)):
        for metric in metrics:
            old = case["old"][section][metric]
            new = case["new"][section][metric]
            if old != new:
                fields.append((section, metric, old, new))
    fields.sort(key=lambda item: len(item[2]), reverse=True)
    for document in documents:
        text = "\n".join(DocxDocument(document["path"]).paragraph_texts())
        operations = []
        for section, metric, old, new in fields:
            count = text.count(old)
            for occurrence in range(count):
                identity = f"{case['case_id']}:{document['family']}:{section}:{metric}:{occurrence}:{old}:{new}"
                operations.append({
                    "target": old,
                    "evidence": f"新数据/更新数据.xlsx#{section}/{metric}",
                    "operation": "replace",
                    "old_value": old,
                    "new_value": new,
                    "review_required": False,
                    "idempotency_key": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32],
                })
        status_identity = f"{case['case_id']}:{document['family']}:document-status"
        operations.append({
            "target": "虚构数据演示旧稿",
            "evidence": "演示任务.json#文档状态",
            "operation": "replace",
            "old_value": "虚构数据演示旧稿",
            "new_value": "虚构数据演示更新版",
            "review_required": False,
            "idempotency_key": hashlib.sha256(status_identity.encode("utf-8")).hexdigest()[:32],
        })
        plan.append({"family": document["family"], "source": f"旧稿/{document['filename']}", "operations": operations})
    return plan


def generate_simple_demo(output_directory: str | Path, seed: int = 20261229, template_root: str | Path | None = None) -> dict[str, Any]:
    output = Path(output_directory).expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"演示目录已存在且非空，请使用新目录：{output}")
    output.mkdir(parents=True, exist_ok=True)
    templates = discover_templates(template_root)
    cases = []
    for index, case_id in enumerate(("案例A", "案例B")):
        case = generate_case_data(case_id, seed + index, ASSET_TYPES[index])
        directory = output / case_id
        old_directory = directory / "旧稿"
        data_files = write_case_data(case, directory)
        documents = create_old_documents(case, old_directory, templates)
        for document in documents:
            errors = validate_synthetic_docx(document["path"])
            if errors:
                raise ValueError(f"{case_id}/{document['family']}去敏检查失败：{'；'.join(errors)}")
        plan = build_update_plan(case, documents)
        manifest = {
            "schema_version": 1,
            "case_id": case_id,
            "title": case["title"],
            "notice": case["data_notice"],
            "asset_type": case["asset_type"],
            "seed": case["seed"],
            "new_data_preview": "新数据/更新数据预览.md",
            "new_data_workbook": "新数据/更新数据.xlsx",
            "new_data_json": "新数据/更新数据.json",
            "documents": plan,
        }
        (directory / "演示任务.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        cases.append({
            "case_id": case_id, "title": case["title"], "directory": str(directory),
            "manifest": str(directory / "演示任务.json"), "preview": data_files["preview"],
            "workbook": data_files["workbook"], "document_count": len(documents),
            "operation_count": sum(len(item["operations"]) for item in plan),
        })
    guide = [
        "# DR 五类文件完整刷稿演示", "",
        "本目录包含两个虚构 ABS 项目。每个项目均有计划说明书、标准条款、监管协议、托管协议和尽调报告五份旧稿，以及可核对的新数据。", "",
        "> 所有参与方和数值均为随机生成的虚构信息，仅用于软件测试。真实模板仅提供样式参考，正文、批注、嵌入内容和元数据均重新生成。", "",
        "## 推荐演示顺序", "",
        "1. 选择案例A或案例B。",
        "2. 打开该案例的 `新数据/更新数据预览.md` 或 `新数据/更新数据.xlsx`，核对旧值和新值。",
        "3. 在 Kimi Code 中要求刷整套材料。系统会逐份生成带修订记录的 Word 更新版，旧稿保持不变。",
        "4. 查看每份文件的状态和修订数量，再选择需要打开的 Word 成果。", "",
        "## 案例", "",
    ]
    for case in cases:
        guide.append(f"- **{case['case_id']}**：{case['title']}，{case['document_count']}份旧稿，{case['operation_count']}处待更新。")
    (output / "演示指南.md").write_text("\n".join(guide) + "\n", encoding="utf-8")
    index = {"output": str(output), "seed": seed, "families": FAMILIES, "cases": cases, "guide": str(output / "演示指南.md")}
    (output / "演示索引.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def generate_demo(output_directory: str | Path, seed: int = 20261229, template_root: str | Path | None = None) -> dict[str, Any]:
    from .full_templates import generate_full_demo

    return generate_full_demo(output_directory, seed, template_root)
