from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from .documents import DocxDocument
from .synthetic_data import FINANCIAL_METRICS, PARTICIPANT_ROLES, PROJECT_METRICS, _party, generate_case_data, write_case_data

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
ORGANIZATION = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9（）()·\-]{2,60}?(?:有限责任公司|股份有限公司|有限公司|会计师事务所（特殊普通合伙）|会计师事务所|律师事务所)")
FULL_DATE = re.compile(r"20\d{2}年\d{1,2}月\d{1,2}日")
NUMBER = re.compile(r"(?<![A-Za-z0-9.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![A-Za-z0-9.])\d+\.\d{2}(?![A-Za-z0-9.])|(?<![A-Za-z0-9.])\d{4,}(?![A-Za-z0-9.])")
YEAR = re.compile(r"(?<!\d)(20\d{2})年")
LEGAL_CONTEXT = re.compile(r"中华人民共和国|管理办法|管理规定|指引|通知|实施细则|业务规则|监督管理办法")
ROLE_PREFIXES = [
    "原始权益人", "实际融资人", "资产服务机构", "增信机构", "计划管理人", "销售机构", "客户名称", "托管银行",
    "监管银行", "法律顾问", "会计师事务所", "评级机构", "法定代表人", "授权代表", "联系人",
    "监管账户提供监管服务的", "专项计划账户提供托管服务的", "而担任监管银行的", "担任监管银行的", "担任托管银行的",
    "根据", "按照", "依据", "其他", "国有", "系指", "具有", "担任", "授予", "核准", "系", "的", "对", "向", "将基础", "将", "与", "和", "及", "或", "被", "作为", "为", "是", "由",
]
ROLE_KEYWORDS = {
    "原始权益人": ("原始权益人", "客户名称"),
    "实际融资人": ("实际融资人", "借款人", "项目公司"),
    "资产服务机构": ("资产服务机构", "运营机构", "业务运营方"),
    "增信机构": ("增信机构", "差额支付", "流动性支持", "回售与赎回", "担保人", "担保机构", "融资担保"),
    "计划管理人": ("计划管理人", "销售机构", "管理人"),
    "托管银行": ("托管银行", "托管人"),
    "监管银行": ("监管银行", "监管人"),
    "法律顾问": ("法律顾问", "律师事务所"),
    "会计师事务所": ("会计师事务所", "审计机构"),
    "评级机构": ("评级机构", "信用评级"),
}
MONEY_ALIASES = {
    "资产总额": ("资产总额", "资产总计"),
    "负债总额": ("负债总额", "负债合计"),
    "所有者权益": ("所有者权益", "股东权益合计", "净资产"),
    "货币资金": ("货币资金",),
    "应收账款": ("应收账款",),
    "营业收入": ("营业收入", "营业总收入"),
    "净利润": ("净利润",),
    "经营活动现金流净额": ("经营活动产生的现金流量净额", "经营活动现金流量净额"),
    "发行规模": ("发行规模", "发行总额", "募集资金规模"),
    "资产池本金": ("资产池本金", "未偿本金余额", "基础资产本金"),
    "预测现金流": ("预测现金流", "预期现金流", "可分配现金流"),
}
REMOVED_PREFIXES = ("customXml/", "word/media/", "word/charts/", "word/embeddings/", "word/activeX/")
REMOVED_PARTS = {
    "word/comments.xml", "word/commentsExtended.xml", "word/commentsIds.xml", "word/people.xml",
    "docProps/custom.xml",
}
STORY_PART = re.compile(r"word/(?:document|header\d+|footer\d+|footnotes|endnotes)\.xml$")


def _text(paragraph: ET.Element) -> str:
    return "".join(node.text or "" for node in paragraph.iter(W + "t"))


def _replace_paragraph_text(paragraph: ET.Element, value: str) -> None:
    nodes = list(paragraph.iter(W + "t"))
    if not nodes:
        return
    remaining = value
    for index, node in enumerate(nodes):
        if index == len(nodes) - 1:
            node.text = remaining
        else:
            length = min(len(node.text or ""), len(remaining))
            node.text = remaining[:length]
            remaining = remaining[length:]
        if node.text and (node.text != node.text.strip() or "  " in node.text):
            node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _clean_revisions(root: ET.Element) -> None:
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in list(root.iter()):
        local = element.tag.rsplit("}", 1)[-1]
        parent = parents.get(element)
        if parent is None:
            continue
        if local in {"del", "moveFrom"}:
            parent.remove(element)
        elif local in {"ins", "moveTo"}:
            position = list(parent).index(element)
            for child in list(element):
                parent.insert(position, child)
                position += 1
            parent.remove(element)
        elif local.endswith("PrChange") or local in {"tblGridChange", "cellIns", "cellDel", "cellMerge"}:
            parent.remove(element)
        elif local in {"commentRangeStart", "commentRangeEnd", "commentReference", "annotationRef"}:
            parent.remove(element)
        elif local in {"drawing", "pict", "object"}:
            placeholder = ET.Element(W + "r")
            text = ET.SubElement(placeholder, W + "t")
            text.text = "【图形及嵌入内容已去敏】"
            parent.insert(list(parent).index(element), placeholder)
            parent.remove(element)


def _candidate_name(value: str) -> str:
    value = re.split(r"[：:，,。；;、\s]", value)[-1]
    changed = True
    while changed:
        changed = False
        for prefix in ROLE_PREFIXES:
            if value.startswith(prefix) and len(value) > len(prefix) + 3:
                value = value[len(prefix):]
                changed = True
    return value


def _organizations(paragraphs: list[str]) -> tuple[dict[str, str], Counter]:
    scores: dict[str, Counter] = defaultdict(Counter)
    occurrences = Counter()
    for text in paragraphs:
        for match in ORGANIZATION.finditer(text):
            name = _candidate_name(match.group())
            if len(name) < 5 or name in {"有限责任公司", "股份有限公司", "有限公司", "会计师事务所", "律师事务所", "信用评级有限公司", "银行股份有限公司", "证券股份有限公司"}:
                continue
            occurrences[name] += 1
            if "客户名称" in text:
                scores[name]["原始权益人"] += 20
            if "原始权益人" in text:
                scores[name]["原始权益人"] += 20
            for role, keywords in ROLE_KEYWORDS.items():
                for keyword in keywords:
                    if keyword in text:
                        scores[name][role] += 5 if keyword != "管理人" else 2
    roles = {}
    for name in occurrences:
        if "证券" in name:
            roles[name] = "计划管理人"
        elif name.endswith("律师事务所"):
            roles[name] = "法律顾问"
        elif "会计师事务所" in name:
            roles[name] = "会计师事务所"
        elif "信用评级" in name:
            roles[name] = "评级机构"
        elif scores[name]:
            roles[name] = scores[name].most_common(1)[0][0]
        else:
            roles[name] = "其他机构"
    return roles, occurrences


class FullTemplateSanitizer:
    def __init__(self, case: dict[str, Any], paragraphs: list[str]):
        self.case = case
        self.paragraphs = paragraphs
        self.rng = random.Random(case["seed"])
        self.roles, self.occurrences = _organizations(paragraphs)
        self.updates: dict[str, dict[str, str]] = {}
        self.number_map: dict[str, dict[str, str]] = {}
        self.year_map: dict[str, tuple[str, str]] = {}
        self.old_paragraphs: list[str] = []
        self.table_rows: list[list[list[str]]] = []
        self.project_observed: set[str] = set()
        self.old_scale = Decimal("0.65") + Decimal(case["seed"] % 5) * Decimal("0.17")
        self.update_scale = Decimal("1.04") + Decimal(case["seed"] % 4) * Decimal("0.03")
        self.participant_aliases: dict[str, str] = {}
        self.organization_map = self._organization_map()
        self.alias_map = self._alias_map()
        self.person_map = self._person_map(paragraphs)

    def _person_map(self, paragraphs: list[str]) -> dict[str, str]:
        names = set()
        patterns = [
            r"(?:A|B)角\s*[：:]\s*([\u4e00-\u9fa5]{2,4})",
            r"(?:法定代表人|授权代表|联系人|经办人|调查人|调\s*查\s*人|负责人|项目经理|编制人|审核人|签字人)\s*[：:]\s*([\u4e00-\u9fa5]{2,4})",
        ]
        for text in paragraphs:
            for pattern in patterns:
                names.update(re.findall(pattern, text))
        suffixes = "甲乙丙丁戊己庚辛壬癸"
        return {name: f"演示人员{suffixes[index % len(suffixes)]}" for index, name in enumerate(sorted(names))}

    def _alias_map(self) -> dict[str, str]:
        stopwords = {
            "中国", "国家", "产业", "发展", "集团", "国控", "投资", "建设", "资产", "资本", "控股", "证券",
            "银行", "水务", "科技", "管理", "服务", "有限", "公司", "城市", "城投", "城投集团", "特殊", "普通", "合伙",
            "根据", "按照", "依据", "其他", "国有", "系指", "具有", "担任", "授予", "核准", "系", "的", "将基础", "将", "与", "和", "及", "或", "被", "作为",
            "优先级", "基础设施", "运营", "创新", "发达", "公司", "棚户",
        }
        aliases = set()
        for name in self.occurrences:
            if self.roles.get(name) not in PARTICIPANT_ROLES:
                continue
            base = re.sub(r"(?:有限责任公司|股份有限公司|有限公司|会计师事务所（特殊普通合伙）|会计师事务所|律师事务所)$", "", name)
            location = re.match(r"^([\u4e00-\u9fa5]{2,6}?)(?:市|县|区)", base)
            remainder = base
            if location:
                aliases.add(location.group(1))
                remainder = base[location.end():]
            brand = re.split(r"产业|国控|投资|建设|水务|资产|融资|科技|保安|证券|银行", remainder)[0]
            if 2 <= len(brand) <= 8:
                aliases.add(brand)
        corpus_text = "\n".join(self.paragraphs)
        aliases.update(re.findall(r"国控(?:水务|自来水|产发)(?:发展公司|公司|发展)?", corpus_text))
        for name in self.occurrences:
            if self.roles.get(name) == "计划管理人" and "证券" in name:
                prefix = _candidate_name(name.split("证券", 1)[0])
                if 2 <= len(prefix) <= 8:
                    for suffix in ("资管", "证券"):
                        alias = prefix + suffix
                        if alias in corpus_text:
                            aliases.add(alias)
        for match in re.finditer(r"以下简称[“\"]([^”\"]+)[”\"]", corpus_text):
            alias = match.group(1).strip()
            if any(key in alias for key in ("水务", "自来水", "产发", "担保", "资管", "证券", "银行", "律师", "会计师", "评级", "集团")):
                aliases.add(alias)
        fragments = ["云汀", "澄川", "远汐", "澜浦", "青屿", "昭宁", "云浦", "临溯"]
        forbidden_parts = (
            "以上", "关于", "以及", "核准", "担任", "聘请", "负责", "具备", "清算", "报告", "母公司",
            "专项", "计划", "优先", "还须", "包括", "具有", "拥有", "依法", "依据", "根据", "按照", "其他", "国有", "为", "系", "是",
        )
        result = {}
        for alias in sorted(aliases):
            if len(alias) < 2 or alias in stopwords or alias.startswith("演示"):
                continue
            if not re.match(r"^[\u4e00-\u9fa5]", alias) or any(part in alias for part in forbidden_parts):
                continue
            scores = Counter()
            for paragraph in self.paragraphs:
                if alias not in paragraph:
                    continue
                for role, keywords in ROLE_KEYWORDS.items():
                    for keyword in keywords:
                        if keyword in paragraph:
                            scores[role] += 5 if keyword != "管理人" else 2
            role = scores.most_common(1)[0][0] if scores else "其他机构"
            if "国控水务" in alias or "国控自来水" in alias:
                role = "资产服务机构"
            elif "国控产发" in alias:
                role = "原始权益人"
            elif "中豫担保" in alias:
                role = "增信机构"
            if role in PARTICIPANT_ROLES:
                replacement = self._short_participant(role, alias)
                for suffix in ("发展公司", "公司", "发展"):
                    if alias.endswith(suffix) and not replacement.endswith(suffix):
                        replacement += suffix
                        break
                result[alias] = replacement
            else:
                result[alias] = fragments[len(result) % len(fragments)]
        return result

    def _role_prefix(self, role: str) -> str:
        value = self.case["old"]["participants"][role]
        for suffix in (
            "产业发展有限公司", "资产运营有限公司", "水务发展有限公司", "自来水有限公司", "控股集团有限公司",
            "证券股份有限公司", "银行股份有限公司", "信用评级有限公司", "会计师事务所（特殊普通合伙）", "律师事务所",
        ):
            if value.endswith(suffix):
                return value[:-len(suffix)]
        return value

    def _asset_service_parts(self, raw: str) -> tuple[str, str]:
        prefix = self._role_prefix("资产服务机构")
        if "自来水" in raw:
            return f"{prefix}自来水有限公司", f"{prefix}自来水"
        if "水务" in raw:
            return f"{prefix}水务发展有限公司", f"{prefix}水务"
        return self.case["old"]["participants"]["资产服务机构"], f"{prefix}资产运营"

    def _short_participant(self, role: str, raw_alias: str) -> str:
        if role == "资产服务机构":
            return self._asset_service_parts(raw_alias)[1]
        prefix = self._role_prefix(role)
        if role == "增信机构":
            return f"{prefix}集团"
        if role in {"计划管理人", "销售机构"}:
            return f"{prefix}资管" if "资管" in raw_alias else f"{prefix}证券"
        if role in {"托管银行", "监管银行"}:
            return f"{prefix}银行"
        if role == "法律顾问":
            return f"{prefix}律师"
        if role == "会计师事务所":
            return f"{prefix}会计师"
        if role == "评级机构":
            return f"{prefix}评级"
        return prefix

    def _organization_map(self) -> dict[str, str]:
        result = {}
        used_roles = set()
        pseudonym_index = 0
        for name in sorted(self.occurrences, key=lambda item: (-self.occurrences[item], len(item), item)):
            role = self.roles[name]
            if role == "计划管理人" and role in used_roles and "销售机构" not in used_roles:
                role = "销售机构"
            if role in PARTICIPANT_ROLES:
                if role == "资产服务机构":
                    replacement, short_name = self._asset_service_parts(name)
                    self.participant_aliases[replacement] = short_name
                    if role not in used_roles:
                        initial = self.case["old"]["participants"][role]
                        self.case["old"]["participants"][role] = replacement
                        if self.case["new"]["participants"][role] == initial:
                            self.case["new"]["participants"][role] = replacement
                else:
                    replacement = self.case["old"]["participants"][role]
                used_roles.add(role)
                new_value = self.case["new"]["participants"][role]
                if replacement != new_value:
                    self.updates[replacement] = {"old": replacement, "new": new_value, "category": f"参与方/{role}"}
            else:
                pseudonym_index += 1
                if "银行" in name:
                    replacement = f"演示银行{pseudonym_index:02d}股份有限公司"
                elif name.endswith("证券股份有限公司"):
                    replacement = f"演示证券{pseudonym_index:02d}股份有限公司"
                elif name.endswith("律师事务所"):
                    replacement = f"演示法律{pseudonym_index:02d}律师事务所"
                elif "会计师事务所" in name:
                    replacement = f"演示审计{pseudonym_index:02d}会计师事务所"
                else:
                    replacement = f"演示机构{pseudonym_index:02d}有限公司"
            result[name] = replacement
        for name in self.occurrences:
            if "银行" not in name:
                continue
            for role in ("托管银行", "监管银行"):
                old = self.case["old"]["participants"][role]
                new = self.case["new"]["participants"][role]
                if old != new:
                    self.updates.setdefault(old, {"old": old, "new": new, "category": f"参与方/{role}"})
        replacements = set(result.values())
        old_custodian = self.case["old"]["participants"]["托管银行"]
        old_regulator = self.case["old"]["participants"]["监管银行"]
        if old_custodian not in replacements and old_regulator in replacements:
            new_custodian = self.case["new"]["participants"]["托管银行"]
            new_regulator = self.case["new"]["participants"]["监管银行"]
            custodian_changed = new_custodian != old_custodian
            regulator_changed = new_regulator != old_regulator
            self.case["old"]["participants"]["托管银行"] = old_regulator
            if regulator_changed and not custodian_changed:
                self.case["new"]["participants"]["托管银行"] = new_regulator
                self.updates[old_regulator] = {"old": old_regulator, "new": new_regulator, "category": "参与方/监管银行及托管银行"}
            elif custodian_changed:
                self.case["new"]["participants"]["监管银行"] = old_regulator
                self.updates[old_regulator] = {"old": old_regulator, "new": new_custodian, "category": "参与方/托管银行"}
            else:
                self.case["new"]["participants"]["托管银行"] = old_regulator
        return result

    def _format_number(self, raw: str) -> tuple[str, str]:
        decimals = len(raw.rsplit(".", 1)[1]) if "." in raw else 0
        quantum = Decimal(1).scaleb(-decimals)
        value = Decimal(raw.replace(",", ""))
        old = (value * self.old_scale).quantize(quantum, rounding=ROUND_HALF_UP)
        new = (old * self.update_scale).quantize(quantum, rounding=ROUND_HALF_UP)
        def render(number: Decimal) -> str:
            return f"{number:,.{decimals}f}" if "," in raw else f"{number:.{decimals}f}"
        return render(old), render(new)

    def _numbers(self, text: str) -> str:
        def replace(match: re.Match) -> str:
            raw = match.group()
            end = match.end()
            if end < len(text) and text[end] in {"年", "条", "章", "款"}:
                return raw
            if match.start() == 0 and re.match(r"\d+\.\d{2}(?:\s|、)", text):
                return raw
            if raw.isdigit() and 1900 <= int(raw) <= 2100:
                return raw
            if raw not in self.number_map:
                old, new = self._format_number(raw)
                self.number_map[raw] = {"old": old, "new": new, "category": "金额及数值"}
                self.updates[old] = {"old": old, "new": new, "category": "金额及数值"}
            return self.number_map[raw]["old"]
        return NUMBER.sub(replace, text)

    def _years(self, text: str) -> str:
        if LEGAL_CONTEXT.search(text):
            return text
        def replace(match: re.Match) -> str:
            raw = match.group(1)
            old_year = str(int(raw) + 1)
            new_year = str(int(raw) + 2)
            self.year_map[raw] = (old_year, new_year)
            self.updates[old_year + "年"] = {"old": old_year + "年", "new": new_year + "年", "category": "报告期间"}
            return old_year + "年"
        return YEAR.sub(replace, text)

    def _contacts(self, text: str) -> str:
        for raw, replacement in self.person_map.items():
            text = text.replace(raw, replacement)
        text = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "demo@example.invalid", text)
        text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "00000000000", text)
        text = re.sub(r"(?<!\d)(?:0\d{2,3}[-— ]?)?\d{7,8}(?!\d)", "00000000", text)
        text = re.sub(r"(?<!\d)\d{12,}(?!\d)", "DEMOACCOUNT00000001", text)
        text = re.sub(r"(法定代表人|授权代表|联系人|经办人|姓名)(\s*[：:]\s*)[\u4e00-\u9fa5·]{2,8}", r"\1\2演示人员", text)
        text = re.sub(r"(注册地址|办公地址|住所|地址)(\s*[：:]\s*)[^，,。；;\n]{2,80}", r"\1\2虚构省虚构市演示路01号", text)
        return text

    def sanitize_text(self, text: str) -> str:
        value = text
        for raw in sorted(self.organization_map, key=len, reverse=True):
            replacement = self.organization_map[raw]
            if "银行" not in raw:
                value = value.replace(raw, replacement)
                continue
            def contextual(match: re.Match) -> str:
                before = value[max(0, match.start() - 50):match.start()]
                custody = before.rfind("托管")
                regulatory = before.rfind("监管")
                if custody < 0 and regulatory < 0:
                    return replacement
                role = "托管银行" if custody > regulatory else "监管银行"
                return self.case["old"]["participants"][role]
            value = re.sub(re.escape(raw), contextual, value)
        for raw in sorted(self.alias_map, key=len, reverse=True):
            value = value.replace(raw, self.alias_map[raw])
        value = self._contacts(value)
        value = self._years(value)
        value = self._numbers(value)
        return value

    def sanitize_package(self, template: Path, output: Path) -> None:
        with ZipFile(template) as archive:
            infos = archive.infolist()
            entries = {item.filename: archive.read(item) for item in infos if not item.is_dir()}
        for name in list(entries):
            if name in REMOVED_PARTS or name.startswith(REMOVED_PREFIXES):
                del entries[name]
        for name in list(entries):
            if not name.endswith((".xml", ".rels")):
                continue
            try:
                root = ET.fromstring(entries[name])
            except ET.ParseError:
                continue
            if STORY_PART.fullmatch(name):
                _clean_revisions(root)
                for paragraph in root.iter(W + "p"):
                    original = _text(paragraph)
                    if not original:
                        continue
                    updated = self.sanitize_text(original)
                    _replace_paragraph_text(paragraph, updated)
                    self.old_paragraphs.append(updated)
                for table in root.iter(W + "tbl"):
                    rows = []
                    for row in table.findall(W + "tr"):
                        rows.append([
                            "\n".join(_text(paragraph) for paragraph in cell.iter(W + "p") if _text(paragraph))
                            for cell in row.findall(W + "tc")
                        ])
                    self.table_rows.append(rows)
                if name == "word/document.xml":
                    body = root.find(W + "body")
                    if body is not None:
                        notice = ET.Element(W + "p")
                        run = ET.SubElement(notice, W + "r")
                        properties = ET.SubElement(run, W + "rPr")
                        ET.SubElement(properties, W + "b")
                        text = ET.SubElement(run, W + "t")
                        text.text = "虚构数据演示旧稿｜完整历史结构去敏版｜所有机构和数值均为合成数据"
                        body.insert(0, notice)
            if name.endswith(".rels"):
                for relationship in list(root):
                    target = relationship.get("Target", "")
                    if relationship.get("TargetMode") == "External" or any(part in target for part in ("comments", "people", "media", "chart", "embedding", "customXml", "attachedTemplate")):
                        root.remove(relationship)
            entries[name] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        entries["docProps/core.xml"] = f'''<?xml version="1.0" encoding="UTF-8"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{self.case['case_id']}完整去敏旧稿</dc:title><dc:creator>DR虚构演示数据生成器</dc:creator><cp:lastModifiedBy>DR虚构演示数据生成器</cp:lastModifiedBy><dc:description>完整历史结构，全部业务信息均已合成化</dc:description></cp:coreProperties>'''.encode("utf-8")
        if "docProps/app.xml" in entries:
            entries["docProps/app.xml"] = '<?xml version="1.0" encoding="UTF-8"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Microsoft Office Word</Application><Company>虚构演示</Company></Properties>'.encode("utf-8")
        for name, data in list(entries.items()):
            if name.endswith((".xml", ".rels")):
                text = data.decode("utf-8")
                for raw in sorted(self.organization_map, key=len, reverse=True):
                    text = text.replace(raw, self.organization_map[raw])
                for raw in sorted(self.alias_map, key=len, reverse=True):
                    text = text.replace(raw, self.alias_map[raw])
                for raw, replacement in self.person_map.items():
                    text = text.replace(raw, replacement)
                entries[name] = text.encode("utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            written = set()
            for info in infos:
                if info.filename not in entries or info.filename in written:
                    continue
                archive.writestr(info, entries[info.filename])
                written.add(info.filename)
            for name, data in entries.items():
                if name not in written:
                    archive.writestr(name, data)

    def _table_metrics(self, table: list[list[str]]) -> dict[str, tuple[str, str]]:
        result = {}
        for row in table:
            for index, cell in enumerate(row):
                for metric, names in MONEY_ALIASES.items():
                    if metric in result or not any(name in cell for name in names):
                        continue
                    if metric == "所有者权益" and any(text in cell for text in ("负债和", "负债及", "少数股东", "归属于")):
                        continue
                    if metric == "负债总额" and "流动负债" in cell:
                        continue
                    if metric == "资产总额" and "流动资产" in cell:
                        continue
                    if metric == "应收账款" and "应收账款融资" in cell:
                        continue
                    matched = next(name for name in names if name in cell)
                    values = [cell.split(matched, 1)[1], *row[index + 1:]]
                    for value in values:
                        match = NUMBER.search(value)
                        if match and match.group() in self.updates:
                            update = self.updates[match.group()]
                            result[metric] = (update["old"], update["new"])
                            break
        return result

    def _align_financial_tables(self) -> None:
        candidates = []
        for table in self.table_rows:
            values = self._table_metrics(table)
            coverage = sum(metric in values for metric in ("资产总额", "负债总额", "所有者权益", "货币资金", "应收账款", "营业收入", "净利润"))
            residual = Decimal("Infinity")
            if all(metric in values for metric in ("资产总额", "负债总额", "所有者权益")):
                assets = Decimal(values["资产总额"][0].replace(",", ""))
                liabilities = Decimal(values["负债总额"][0].replace(",", ""))
                equity = Decimal(values["所有者权益"][0].replace(",", ""))
                residual = abs(assets - liabilities - equity)
            candidates.append((residual, -coverage, values))
        if not candidates:
            self.financial_table_metrics = set()
            return
        candidates.sort(key=lambda item: (item[0], item[1]))
        selected = candidates[0][2]
        self.financial_table_metrics = set(selected)
        for values in (selected, *(item[2] for item in candidates[1:])):
            for metric, (old, new) in values.items():
                if metric not in self.case["old"]["financials"]:
                    continue
                self.case["old"]["financials"].setdefault(metric, old)
                if metric not in selected or values is selected:
                    self.case["old"]["financials"][metric] = old
                    self.case["new"]["financials"][metric] = new
        if all(metric in selected for metric in ("资产总额", "负债总额")):
            assets = Decimal(selected["资产总额"][0].replace(",", ""))
            liabilities = Decimal(selected["负债总额"][0].replace(",", ""))
            ratio = f"{(liabilities / assets * 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}%"
            self.case["old"]["financials"]["资产负债率"] = ratio
            self.case["new"]["financials"]["资产负债率"] = ratio

    def align_case_data(self) -> None:
        self._align_financial_tables()
        for section in ("financials", "project"):
            for metric, names in MONEY_ALIASES.items():
                if metric not in self.case["old"][section]:
                    continue
                if section == "financials" and metric in getattr(self, "financial_table_metrics", set()):
                    continue
                for paragraph in self.old_paragraphs:
                    positions = [(paragraph.find(name), name) for name in names if paragraph.find(name) >= 0]
                    if not positions:
                        continue
                    position, matched_name = min(positions, key=lambda item: item[0])
                    tail = paragraph[position + len(matched_name):]
                    match = NUMBER.search(tail)
                    if match is None or match.group() not in self.updates:
                        continue
                    update = self.updates[match.group()]
                    self.case["old"][section][metric] = update["old"]
                    self.case["new"][section][metric] = update["new"]
                    if section == "project":
                        self.project_observed.add(metric)
                    break
        percentage_aliases = {
            "资产负债率": ("资产负债率",), "优先级占比": ("优先级占比",),
            "优先级票面利率": ("票面利率", "收益率"), "托管费率": ("托管费率", "托管费"),
        }
        for metric, names in percentage_aliases.items():
            section = "financials" if metric == "资产负债率" else "project"
            if metric == "资产负债率" and {"资产总额", "负债总额"}.issubset(getattr(self, "financial_table_metrics", set())):
                continue
            for paragraph in self.old_paragraphs:
                if not any(name in paragraph for name in names):
                    continue
                match = re.search(r"\d+(?:\.\d+)?%", paragraph)
                if match:
                    self.case["old"][section][metric] = match.group()
                    self.case["new"][section][metric] = match.group()
                    if section == "project":
                        self.project_observed.add(metric)
                    break
        for paragraph in self.old_paragraphs:
            if "产品期限" in paragraph:
                match = re.search(r"\d+年", paragraph)
                if match:
                    self.case["old"]["project"]["产品期限"] = match.group()
                    self.case["new"]["project"]["产品期限"] = match.group()
                    self.project_observed.add("产品期限")
                    break
        for paragraph in self.old_paragraphs:
            if "债项评级" in paragraph or "信用评级" in paragraph:
                match = re.search(r"AAA|AA\+|AA", paragraph)
                if match:
                    self.case["old"]["project"]["债项评级"] = match.group()
                    self.case["new"]["project"]["债项评级"] = match.group()
                    self.project_observed.add("债项评级")
                    break
        for paragraph in self.old_paragraphs:
            if "归集频率" in paragraph or "归集安排" in paragraph:
                match = re.search(r"按月|按季|按年", paragraph)
                if match:
                    self.case["old"]["project"]["归集频率"] = match.group()
                    self.case["new"]["project"]["归集频率"] = match.group()
                    self.project_observed.add("归集频率")
                    break
        for paragraph in self.old_paragraphs:
            if "现金流覆盖倍数" in paragraph:
                match = re.search(r"\d+(?:\.\d+)?倍", paragraph)
                if match:
                    self.case["old"]["project"]["现金流覆盖倍数"] = match.group()
                    self.case["new"]["project"]["现金流覆盖倍数"] = match.group()
                    self.project_observed.add("现金流覆盖倍数")
                    break
        title = next((paragraph.strip() for paragraph in self.old_paragraphs if "资产支持专项计划" in paragraph and len(paragraph.strip()) < 120), None)
        if title:
            self.case["old"]["project"]["专项计划名称"] = title
            self.case["new"]["project"]["专项计划名称"] = title
        amount_pattern = re.compile(r"(" + NUMBER.pattern + r").{0,3}?(亿元|万元|元)")
        for paragraph in self.old_paragraphs:
            if "发行金额总计" not in paragraph or "优先级资产支持证券" not in paragraph:
                continue
            amounts = []
            for match in amount_pattern.finditer(paragraph):
                raw, unit = match.group(1), match.group(2)
                if raw not in self.updates:
                    continue
                update = self.updates[raw]
                factor = Decimal(10000) if unit == "亿元" else Decimal(1) if unit == "万元" else Decimal("0.0001")
                old_amount = Decimal(update["old"].replace(",", "")) * factor
                new_amount = Decimal(update["new"].replace(",", "")) * factor
                amounts.append((old_amount, new_amount))
            if amounts:
                total = amounts[0]
                self.case["old"]["project"]["发行规模"] = f"{total[0].quantize(Decimal('0.01')):,.2f}"
                self.case["new"]["project"]["发行规模"] = f"{total[1].quantize(Decimal('0.01')):,.2f}"
                self.project_observed.add("发行规模")
                if len(amounts) > 1 and total[0] > 0:
                    old_ratio = (amounts[1][0] / total[0] * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    new_ratio = (amounts[1][1] / total[1] * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    self.case["old"]["project"]["优先级占比"] = f"{old_ratio:.2f}%"
                    self.case["new"]["project"]["优先级占比"] = f"{new_ratio:.2f}%"
                    self.project_observed.add("优先级占比")
                break
        years = [int(item[0]) for item in self.year_map.values()]
        if years:
            old_year = Counter(years).most_common(1)[0][0]
            new_year = old_year + 1
            report_dates = [match.group() for paragraph in self.old_paragraphs if re.search(r"报告基准日|报告期末|资产负债表日|报表日", paragraph) for match in FULL_DATE.finditer(paragraph)]
            draft_dates = [match.group() for paragraph in self.old_paragraphs if re.search(r"文稿日期|签署日期|编制日期|出具日期|报告日期", paragraph) for match in FULL_DATE.finditer(paragraph)]
            old_date = report_dates[0] if report_dates else f"{old_year}年12月31日"
            draft_date = draft_dates[0] if draft_dates else old_date
            self.case["old"]["project"].update({"报告基准日": old_date, "报告期间": f"{old_year}年度", "文稿日期": draft_date})
            self.case["new"]["project"].update({
                "报告基准日": re.sub(r"^20\d{2}", str(int(old_date[:4]) + 1), old_date),
                "报告期间": f"{new_year}年度",
                "文稿日期": re.sub(r"^20\d{2}", str(int(draft_date[:4]) + 1), draft_date),
            })
        for metric in ("发行规模", "优先级占比", "优先级票面利率", "产品期限", "债项评级", "资产池本金", "预测现金流", "现金流覆盖倍数", "归集频率", "托管费率"):
            if metric not in self.project_observed:
                self.case["old"]["project"][metric] = "未单列"
                self.case["new"]["project"][metric] = "未单列"
        for section, metrics in (("participants", PARTICIPANT_ROLES), ("financials", FINANCIAL_METRICS), ("project", PROJECT_METRICS)):
            for metric in metrics:
                old = self.case["old"][section][metric]
                new = self.case["new"][section][metric]
                if old != new:
                    self.updates.setdefault(old, {"old": old, "new": new, "category": f"{section}/{metric}"})


def _paragraphs_from_templates(templates: dict[str, Path | None]) -> list[str]:
    paragraphs = []
    for template in templates.values():
        if template is None:
            continue
        with ZipFile(template) as archive:
            for name in archive.namelist():
                if not STORY_PART.fullmatch(name):
                    continue
                try:
                    root = ET.fromstring(archive.read(name))
                except ET.ParseError:
                    continue
                paragraphs.extend(_text(paragraph) for paragraph in root.iter(W + "p") if _text(paragraph))
    return paragraphs


class _ParagraphMapper:
    def __init__(self, updates: dict[str, dict[str, str]]):
        items = [update for update in updates.values() if update["old"] != update["new"]]
        self.numbers = {
            item["old"]: item for item in items
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", item["old"])
        }
        self.years = {item["old"]: item for item in items if re.fullmatch(r"20\d{2}年", item["old"])}
        self.literals = sorted([
            item for item in items
            if item["old"] not in self.numbers and item["old"] not in self.years
            and not (YEAR.search(item["old"]) and any(year in item["old"] for year in self.years))
        ], key=lambda item: len(item["old"]), reverse=True)

    def apply_with_spans(self, text: str) -> tuple[str, list[tuple[int, int, str, str, str]]]:
        occupied = bytearray(len(text))
        spans: list[tuple[int, int, str, str, str]] = []

        def claim(start: int, end: int) -> bool:
            if any(occupied[index] for index in range(start, end)):
                return False
            for index in range(start, end):
                occupied[index] = 1
            return True

        for item in self.literals:
            old = item["old"]
            position = text.find(old)
            while position >= 0:
                end = position + len(old)
                if claim(position, end):
                    spans.append((position, end, old, item["new"], item["category"]))
                position = text.find(old, position + 1)
        for match in YEAR.finditer(text):
            item = self.years.get(match.group())
            if item and claim(match.start(), match.end()):
                spans.append((match.start(), match.end(), item["old"], item["new"], item["category"]))
        for match in NUMBER.finditer(text):
            item = self.numbers.get(match.group())
            if item and claim(match.start(), match.end()):
                spans.append((match.start(), match.end(), item["old"], item["new"], item["category"]))
        spans.sort(key=lambda item: item[0])
        value = []
        cursor = 0
        for start, end, _old, new, _category in spans:
            value.append(text[cursor:start])
            value.append(new)
            cursor = end
        value.append(text[cursor:])
        return "".join(value), spans

    def apply(self, text: str) -> str:
        return self.apply_with_spans(text)[0]


def _build_full_update_plan(case: dict[str, Any], documents: list[dict[str, Any]], updates: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    updates = dict(updates)
    updates["虚构数据演示旧稿"] = {
        "old": "虚构数据演示旧稿", "new": "虚构数据演示更新版", "category": "文档状态",
    }
    mapper = _ParagraphMapper(updates)
    plan = []
    for document in documents:
        with ZipFile(document["path"]) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
        positioned = []
        for index, paragraph in enumerate(root.iter(W + "p"), 1):
            old = _text(paragraph)
            if not old:
                continue
            _new, spans = mapper.apply_with_spans(old)
            for start, end, old_value, new_value, category in spans:
                identity = f"full-range:{case['case_id']}:{document['family']}:{index}:{start}:{end}:{old_value}:{new_value}"
                operation = {
                    "target": f"paragraph:{index}:{start}:{end}", "evidence": f"新数据/更新数据.xlsx#{category}",
                    "operation": "range_update", "old_value": old_value, "new_value": new_value,
                    "review_required": False,
                    "idempotency_key": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32],
                }
                positioned.append((index, start, operation))
        positioned.sort(key=lambda item: (item[0], item[1]), reverse=True)
        plan.append({"family": document["family"], "source": f"旧稿/{document['filename']}", "operations": [item[2] for item in positioned]})
    return plan


def _write_baseline(case: dict[str, Any], updates: dict[str, dict[str, str]], directory: Path) -> None:
    baseline = {
        "case_id": case["case_id"], "seed": case["seed"], "notice": case["data_notice"],
        "participants": case["old"]["participants"],
        "values": list(updates.values()),
        "usage": "这些值均来自完整去敏旧稿，可在不改动旧稿的情况下生成另一组随机新数据。",
    }
    (directory / "新数据" / "可复用基线.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")


def _sensitive_remnants(path: Path, sanitizer: FullTemplateSanitizer) -> list[str]:
    with ZipFile(path) as archive:
        text = "\n".join(
            archive.read(name).decode("utf-8", errors="ignore")
            for name in archive.namelist() if name.endswith((".xml", ".rels"))
        )
    synthetic_names = [
        *sanitizer.case["old"]["participants"].values(),
        *sanitizer.case["new"]["participants"].values(),
    ]
    return [
        raw for raw in (*sanitizer.organization_map, *sanitizer.alias_map, *sanitizer.person_map)
        if raw and raw in text
        and sanitizer.organization_map.get(raw) != raw
        and sanitizer.alias_map.get(raw) != raw
        and sanitizer.person_map.get(raw) != raw
        and not any(raw in synthetic_name for synthetic_name in synthetic_names)
    ]


def _variant_number(value: str, factor: Decimal) -> str:
    decimals = len(value.rsplit(".", 1)[1]) if "." in value else 0
    quantum = Decimal(1).scaleb(-decimals)
    number = Decimal(value.replace(",", "")) * factor
    number = number.quantize(quantum, rounding=ROUND_HALF_UP)
    return f"{number:,.{decimals}f}" if "," in value else f"{number:.{decimals}f}"


def generate_update_variant(case_directory: str | Path, seed: int) -> dict[str, Any]:
    directory = Path(case_directory).expanduser().resolve()
    baseline_path = directory / "新数据" / "可复用基线.json"
    source_manifest_path = directory / "演示任务.json"
    if not baseline_path.is_file() or not source_manifest_path.is_file():
        raise FileNotFoundError("该案例缺少可复用基线或演示任务，无法生成数据变体")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    source_data = json.loads((directory / source_manifest["new_data_json"]).read_text(encoding="utf-8"))
    rng = random.Random(seed)
    case = copy.deepcopy(source_data)
    case["case_id"] = f"{source_data['case_id']}-变体{seed}"
    case["seed"] = seed
    case["title"] = source_data["title"] + "（新数据变体）"
    case["new"] = copy.deepcopy(case["old"])
    factor = Decimal("1.03") + Decimal(seed % 6) * Decimal("0.025")
    updates: dict[str, dict[str, str]] = {}
    for value in baseline["values"]:
        old = value["old"]
        category = value["category"]
        if category.startswith("参与方/"):
            continue
        if category == "金额及数值" or re.fullmatch(r"[\d,]+(?:\.\d+)?", old):
            new = _variant_number(old, factor)
        elif re.fullmatch(r"20\d{2}年", old):
            new = str(int(old[:4]) + 1) + "年"
        elif re.match(r"20\d{2}年", old):
            new = re.sub(r"^20\d{2}", str(int(old[:4]) + 1), old)
        elif category == "project/优先级票面利率":
            new = f"{Decimal(rng.randrange(210, 381)) / Decimal(100):.2f}%"
        else:
            continue
        updates[old] = {"old": old, "new": new, "category": category}
    changed_roles = rng.sample(["托管银行", "监管银行", "法律顾问", "会计师事务所", "评级机构"], 2)
    for role in changed_roles:
        old = baseline["participants"][role]
        new = _party(role, rng)
        while new == old:
            new = _party(role, rng)
        case["new"]["participants"][role] = new
        updates[old] = {"old": old, "new": new, "category": f"参与方/{role}"}
    for section, metrics in (("financials", FINANCIAL_METRICS), ("project", PROJECT_METRICS)):
        for metric in metrics:
            old = case["old"][section][metric]
            if metric == "资产负债率":
                continue
            if metric in {"报告基准日", "报告期间", "文稿日期"}:
                case["new"][section][metric] = re.sub(r"20\d{2}", lambda match: str(int(match.group()) + 1), old)
            elif metric == "优先级票面利率":
                case["new"][section][metric] = updates.get(old, {"new": old})["new"]
            elif re.fullmatch(r"[\d,]+(?:\.\d+)?", old):
                case["new"][section][metric] = _variant_number(old, factor)
            if old in updates:
                case["new"][section][metric] = updates[old]["new"]
    case["完整更新映射"] = list(updates.values())
    variant = directory / f"数据变体_{seed}"
    if variant.exists() and any(variant.iterdir()):
        raise FileExistsError(f"数据变体目录已存在且非空：{variant}")
    data_files = write_case_data(case, variant)
    source_documents = []
    for document in source_manifest["documents"]:
        path = (directory / document["source"]).resolve()
        source_documents.append({"family": document["family"], "filename": path.name, "path": path})
    plan = _build_full_update_plan(case, source_documents, updates)
    for document in plan:
        document["source"] = "../" + document["source"]
    manifest = {
        **{key: value for key, value in source_manifest.items() if key not in {"documents", "seed", "title", "new_data_preview", "new_data_workbook", "new_data_json"}},
        "case_id": case["case_id"], "title": case["title"], "seed": seed,
        "new_data_preview": "新数据/更新数据预览.md", "new_data_workbook": "新数据/更新数据.xlsx",
        "new_data_json": "新数据/更新数据.json", "documents": plan,
        "baseline": "../新数据/可复用基线.json", "variant_of": source_data["case_id"],
    }
    (variant / "演示任务.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "case_id": case["case_id"], "directory": str(variant), "manifest": str(variant / "演示任务.json"),
        "preview": data_files["preview"], "workbook": data_files["workbook"],
        "document_count": len(plan), "operation_count": sum(len(item["operations"]) for item in plan),
        "seed": seed,
    }


def generate_full_demo(output_directory: str | Path, seed: int = 20261229, template_root: str | Path | None = None) -> dict[str, Any]:
    from . import synthetic_documents as base

    output = Path(output_directory).expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"演示目录已存在且非空，请使用新目录：{output}")
    templates = base.discover_templates(template_root)
    missing = [family for family in base.FAMILIES if templates.get(family) is None]
    if missing:
        raise FileNotFoundError("完整场景需要真实历史模板，缺少：" + "、".join(missing))
    paragraphs = _paragraphs_from_templates(templates)
    output.mkdir(parents=True, exist_ok=True)
    cases = []
    for index, case_id in enumerate(("案例A", "案例B")):
        case = generate_case_data(case_id, seed + index, "供水收费收益权")
        directory = output / case_id
        sanitizer = FullTemplateSanitizer(case, paragraphs)
        documents = []
        for family in base.FAMILIES:
            filename = f"{base.FILE_PREFIX[family]}_{family}_旧稿.docx"
            path = directory / "旧稿" / filename
            sanitizer.sanitize_package(templates[family], path)
            errors = base.validate_synthetic_docx(path)
            remnants = _sensitive_remnants(path, sanitizer)
            if remnants:
                errors.append("存在真实名称残留：" + "、".join(remnants[:5]))
            if errors:
                raise ValueError(f"{case_id}/{family}去敏检查失败：{'；'.join(errors)}")
            documents.append({"family": family, "filename": filename, "path": path})
        sanitizer.align_case_data()
        updates = list(sanitizer.updates.values())
        case["完整更新映射"] = updates
        data_files = write_case_data(case, directory)
        _write_baseline(case, sanitizer.updates, directory)
        plan = _build_full_update_plan(case, documents, sanitizer.updates)
        manifest = {
            "schema_version": 2, "case_id": case_id, "title": case["title"], "notice": case["data_notice"],
            "asset_type": case["asset_type"], "seed": case["seed"],
            "template_mode": "完整历史结构去敏", "baseline": "新数据/可复用基线.json",
            "new_data_preview": "新数据/更新数据预览.md", "new_data_workbook": "新数据/更新数据.xlsx",
            "new_data_json": "新数据/更新数据.json", "documents": plan,
        }
        (directory / "演示任务.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        cases.append({
            "case_id": case_id, "title": case["title"], "directory": str(directory),
            "manifest": str(directory / "演示任务.json"), "preview": data_files["preview"],
            "workbook": data_files["workbook"], "document_count": len(documents),
            "operation_count": sum(len(item["operations"]) for item in plan),
            "paragraph_count": sum(len(DocxDocument(item["path"]).paragraphs) for item in documents),
            "table_count": sum(len(DocxDocument(item["path"]).tables) for item in documents),
        })
    guide = [
        "# DR 完整历史结构刷稿演示", "",
        "两个案例均保留真实历史文件的章节、条款、表格和主体内容，仅进行完整去敏和合成化。全部机构、金额、日期及联系方式均为虚构。", "",
        "每个案例包含计划说明书、标准条款、监管协议、托管协议、尽调报告五份完整旧稿，以及中文新数据预览、Excel 数据表和可复用基线。", "",
        "先在 Kimi Code 中查看新数据，再刷整套材料。旧稿保持不变，成果带 Word 修订记录。", "",
    ]
    for case in cases:
        guide.append(f"- **{case['case_id']}**：{case['document_count']}份完整旧稿，{case['paragraph_count']}个正文段落，{case['table_count']}个表格，{case['operation_count']}处更新。")
    output.mkdir(parents=True, exist_ok=True)
    (output / "演示指南.md").write_text("\n".join(guide) + "\n", encoding="utf-8")
    index = {"output": str(output), "seed": seed, "families": base.FAMILIES, "cases": cases, "guide": str(output / "演示指南.md"), "template_mode": "完整历史结构去敏"}
    (output / "演示索引.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index
