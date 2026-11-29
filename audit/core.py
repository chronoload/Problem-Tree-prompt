#!/usr/bin/env python3
"""配置化审核系统核心引擎。

设计原理（上下文丢失时按此顺序重读即可恢复理解）：

1. 全部验收标准外部化：
   - rules/*.yaml        结构与用语规则（阈值、开关、逻辑用词）
   - lexicon/*.csv       词典（禁用词及替换、专业术语白名单）
   - specs/domains.yaml  12 册领域规格与具名对象清单
   - schema/*.json       JSON Schema，校验配置自身与报告结构
   本文件只放「读取配置 → 解析文本 → 执行规则」的函数与类，不含任何硬编码词表。

2. 数据流：
   YAML/CSV/JSON → Config → parse(文件) → Parsed → check(Parsed, Config, 册号)
   → 报告 dict（结构符合 schema/report.schema.json）→ cli.py 呈现或落盘。

3. 扩展方式：加词改 csv，加规则改 yaml，加校验维度改 core.py 的 CHECKERS，
   不需改动 cli.py；新增领域只需在 domains.yaml 增加一册。

依赖：PyYAML、jsonschema（沙箱已预装）。
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent
TREE_ROOT = Path("/data/workspace/系统生物学问题树")


# ---------------------------------------------------------------- 配置层


@dataclass
class Config:
    structure: dict
    leaf_abstract: dict
    terminology: dict
    domains: dict
    banned: list[dict]
    bio_terms: list[dict]
    config_schema: dict
    report_schema: dict
    sources: dict = field(default_factory=dict)

    @property
    def substitutions(self) -> dict[str, str]:
        return {r["word"]: r["substitution"] for r in self.banned
                if r["enabled"] == "1" and r["substitution"]}

    @property
    def banned_words(self) -> list[str]:
        return [r["word"] for r in self.banned if r["enabled"] == "1"]

    def objects_of(self, book: str | None) -> list[str]:
        if book is None:  # 总集：12 册对象清单并集
            seen: list[str] = []
            for spec in self.domains["books"].values():
                for w in spec["objects"]:
                    if w not in seen:
                        seen.append(w)
            return seen
        return list(self.domains["books"][book]["objects"])


def _yaml(path: Path):
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def _csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_config(root: Path = ROOT) -> Config:
    """加载全部配置。配置文件缺失会直接抛错，避免静默使用旧规则。"""
    structure = _yaml(root / "rules/structure.yaml")
    leaf = _yaml(root / "rules/leaf_abstract.yaml")
    term = _yaml(root / "rules/terminology.yaml")
    domains = _yaml(root / "specs/domains.yaml")
    banned = _csv(root / "lexicon/banned.csv")
    terms = _csv(root / "lexicon/bio_terms.csv")
    cs = json.loads((root / "schema/config.schema.json").read_text(encoding="utf-8"))
    rs = json.loads((root / "schema/report.schema.json").read_text(encoding="utf-8"))
    return Config(structure, leaf, term, domains, banned, terms, cs, rs,
                  {"structure": "rules/structure.yaml",
                   "leaf_abstract": "rules/leaf_abstract.yaml",
                   "terminology": "rules/terminology.yaml",
                   "domains": "specs/domains.yaml",
                   "banned": "lexicon/banned.csv",
                   "bio_terms": "lexicon/bio_terms.csv",
                   "config_schema": "schema/config.schema.json",
                   "report_schema": "schema/report.schema.json"})


def validate_config(cfg: Config) -> list[str]:
    """用 config.schema.json 校验各 YAML 配置的最小契约。"""
    errs: list[str] = []
    for name, obj in [("structure", cfg.structure), ("leaf_abstract", cfg.leaf_abstract),
                      ("terminology", cfg.terminology), ("domains", cfg.domains)]:
        try:
            jsonschema.validate(obj, cfg.config_schema)
        except jsonschema.ValidationError as e:
            errs.append(f"{cfg.sources[name]}: {e.message}")
    return errs


# ---------------------------------------------------------------- 解析层


@dataclass
class Line:
    index: int          # 1 起的行号
    level: int          # 缩进层级，1 起
    nid: str | None     # 编号，如 A.1.1.1
    text: str           # 编号之后的题面
    raw: str            # 原始整行


@dataclass
class Parsed:
    path: Path
    lines: list[str]
    items: list[Line]
    h1_count: int
    forbidden_headings: list[str]
    non_list_lines: list[tuple[int, str]]
    hr_lines: list[int]
    table_lines: list[int]
    fence_lines: list[int]
    citation_lines: list[int]


def parse(path: Path, cfg: Config) -> Parsed:
    lines = path.read_text(encoding="utf-8").splitlines()
    st = cfg.structure
    pat = re.compile(st["body"]["item_pattern"])
    step = st["body"]["indent_spaces"]

    items: list[Line] = []
    non_list: list[tuple[int, str]] = []
    for i, raw in enumerate(lines, 1):
        m = pat.match(raw)
        if m:
            indent = len(raw) - len(raw.lstrip(" "))
            level = indent // step + 1
            items.append(Line(i, level, m.group(1), raw[m.end():].strip(), raw))
            continue
        if i == 1 and raw.startswith("# "):
            continue
        if raw.strip():
            non_list.append((i, raw))

    return Parsed(
        path=path, lines=lines, items=items,
        h1_count=sum(1 for l in lines if l.startswith("# ")),
        forbidden_headings=[l for l in lines
                            if any(re.match(rf"^#{{{k}}} ", l)
                                   for k in st["forbidden_heading_levels"])],
        non_list_lines=non_list,
        hr_lines=[i for i, l in enumerate(lines, 1) if l.strip() == "---"],
        table_lines=[i for i, l in enumerate(lines, 1) if l.strip().startswith("|")],
        fence_lines=[i for i, l in enumerate(lines, 1) if l.strip().startswith("```")],
        citation_lines=[i for i, l in enumerate(lines, 1)
                        if re.search(st["body"]["citation_pattern"], l)],
    )


# ---------------------------------------------------------------- 规则层


def _err(errors: list[dict], code: str, message: str, line: int = 0):
    errors.append({"code": code, "message": message, "line": line})


def check(p: Parsed, cfg: Config, book: str | None) -> dict:
    """对一份树执行全部规则。book=None 表示总集（对象清单取 12 册并集）。"""
    st, leaf, term = cfg.structure, cfg.leaf_abstract, cfg.terminology
    errors: list[dict] = []
    items = p.items
    levels = [x.level for x in items]
    ids = [x.nid for x in items]
    leaf_idx = [i for i in range(len(items))
                if i == len(items) - 1 or levels[i + 1] <= levels[i]]
    depth = max(levels) if levels else 0

    # 1. 骨架
    if p.h1_count != st["h1"]["count"]:
        _err(errors, "H1", f"一级标题 {p.h1_count} 个，要求 {st['h1']['count']} 个")
    if p.forbidden_headings:
        _err(errors, "HEADING", f"出现被禁标题：{p.forbidden_headings[:2]}")
    if st["body"]["list_only"] and p.non_list_lines:
        _err(errors, "NON_LIST", f"非列表正文 {len(p.non_list_lines)} 处，首处第 {p.non_list_lines[0][0]} 行")
    if st["forbid_horizontal_rule"] and p.hr_lines:
        _err(errors, "HR", f"分隔线出现在行 {p.hr_lines[:3]}")
    if st["body"]["forbid_tables"] and p.table_lines:
        _err(errors, "TABLE", f"表格行 {p.table_lines[:3]}")
    if st["body"]["forbid_code_fences"] and p.fence_lines:
        _err(errors, "FENCE", f"代码围栏行 {p.fence_lines[:3]}")
    if st["body"]["forbid_citation_marks"] and p.citation_lines:
        _err(errors, "CITE", f"引用标记行 {p.citation_lines[:3]}")

    # 2. 编号：段数 = 层级 + 1；父编号前缀；同父递增；全局唯一
    num = st["numbering"]
    if num["unique"] and len(set(ids)) != len(ids):
        dup = [k for k, v in Counter(ids).items() if v > 1]
        _err(errors, "DUP_ID", f"重复编号 {dup[:3]}")
    stack: dict[int, str] = {}
    by_parent: dict[str, list[int]] = defaultdict(list)
    for x in items:
        seg = x.nid.split(".")
        if num["segments_equal_level_plus_one"] and len(seg) != x.level + 1:
            _err(errors, "SEG_LEVEL", f"{x.nid} 段数 {len(seg)} 与层级 {x.level} 不符", x.index)
        if num["prefix_nesting"] and x.level > 1:
            parent = ".".join(seg[:-1])
            if stack.get(x.level - 1) != parent:
                _err(errors, "PARENT", f"{x.nid} 的父编号应为 {stack.get(x.level - 1)}", x.index)
        stack[x.level] = x.nid
        for k in list(stack):
            if k > x.level:
                del stack[k]
        by_parent[".".join(seg[:-1])].append(int(seg[-1]))
    if num["ascending_siblings"]:
        for parent, seq in by_parent.items():
            if seq != sorted(seq):
                _err(errors, "ORDER", f"同父编号非递增：{parent}")

    # 3. 规模与问句
    if not st["depth"]["min"] <= depth <= st["depth"]["max"]:
        _err(errors, "DEPTH", f"层数 {depth} 超出 {st['depth']['min']}–{st['depth']['max']}")
    if len(items) < st["nodes"]["min"]:
        _err(errors, "NODES", f"节点 {len(items)} 少于 {st['nodes']['min']}")
    if len(leaf_idx) < st["leaves"]["min"]:
        _err(errors, "LEAVES", f"叶 {len(leaf_idx)} 少于 {st['leaves']['min']}")
    if st["question"]["every_line"]:
        bad = [x for x in items if not x.text.rstrip().endswith(st["question"]["mark"])]
        if bad:
            _err(errors, "QMARK", f"{len(bad)} 条未以问号结尾，首条 {bad[0].nid}")

    text_all = "\n".join(p.lines)

    # 4. 硬性禁用词典（csv 驱动）
    for w in cfg.banned_words:
        if w in text_all:
            _err(errors, "BANNED", f"禁用词命中：{w}")

    # 5. 叶节点抽象词（yaml 驱动）
    for i in leaf_idx:
        for w in leaf["words"]:
            if w in items[i].text:
                _err(errors, "LEAF_ABS", f"叶抽象词：{w}（{items[i].nid}）", items[i].index)
        for w in leaf["abstract_names_L1_L4_only"]:
            if w in items[i].text:
                _err(errors, "LEAF_NAME", f"抽象层名称出现在叶：{w}（{items[i].nid}）", items[i].index)

    # 6. 具名对象清单（domains.yaml 驱动）
    expected = cfg.objects_of(book)
    hit = [w for w in expected if w in text_all]
    missing = [w for w in expected if w not in text_all]
    if missing:
        _err(errors, "OBJECT", f"具名对象缺失 {len(missing)} 项：{missing[:6]}")

    # 7. 上升节点：只准 L2，每 L1 分支至多一条，不得落在叶
    asc = st["ascending_node"]
    ups: list[tuple[int, Line]] = [(i, x) for i, x in enumerate(items) if asc["keyword"] in x.text]
    per_branch: Counter = Counter()
    for i, x in ups:
        branch = ".".join(x.nid.split(".")[:2])
        per_branch[branch] += 1
        if x.level != asc["allowed_level"]:
            _err(errors, "ASC_LEVEL", f"上升节点层级 {x.level} 不是 {asc['allowed_level']}：{x.nid}", x.index)
        if asc["forbid_at_leaf"] and i in leaf_idx:
            _err(errors, "ASC_LEAF", f"上升节点落在叶：{x.nid}", x.index)
    for branch, c in per_branch.items():
        if c > asc["max_per_l1_branch"]:
            _err(errors, "ASC_COUNT", f"分支 {branch} 上升节点 {c} 条，超过上限")

    # 8. 用语一致性（terminology.yaml 驱动）
    for w in term["forbid_en_connectors"]:
        if w.lower() in text_all.lower():
            _err(errors, "EN_CONN", f"英文连接词命中：{w}")
    for w in term["forbid_metaphor_markers"]:
        if w in text_all:
            _err(errors, "METAPHOR", f"比喻标记命中：{w}")
    for wrong, right in term["logic_corrections"].items():
        if wrong in text_all:
            _err(errors, "LOGIC", f"逻辑用词「{wrong}」应写作「{right}」")

    report = {"target": book or "总集", "passed": not errors,
              "nodes": len(items), "leaves": len(leaf_idx), "depth": depth,
              "objects_expected": len(expected), "objects_hit": len(hit),
              "ascending_nodes": len(ups), "errors": errors}
    jsonschema.validate(report, cfg.report_schema)
    return report


# ---------------------------------------------------------------- 工具层


def targets(cfg: Config, books: list[str], include_total: bool) -> list[tuple[str | None, Path]]:
    """把 CLI 里的册号解析成 (册号或 None, 路径) 列表。"""
    out: list[tuple[str | None, Path]] = []
    for b in books:
        fs = sorted(TREE_ROOT.glob(f"{b}_*.md"))
        if not fs:
            raise FileNotFoundError(f"册号 {b} 无对应文件")
        out.append((b, fs[0]))
    if include_total:
        out.append((None, TREE_ROOT / "系统生物学问题树_总集.md"))
    return out


def normalize_text(text: str, cfg: Config) -> tuple[str, list[tuple[str, str]]]:
    """按 banned.csv 的替换列改写文本；返回新文本与替换记录。"""
    applied: list[tuple[str, str]] = []
    for w, r in cfg.substitutions.items():
        if w in text:
            text = text.replace(w, r)
            applied.append((w, r))
    return text, applied


def format_report(r: dict) -> str:
    head = (f"{r['target']}: 层{r['depth']} 节点{r['nodes']} 叶{r['leaves']} "
            f"对象{r['objects_hit']}/{r['objects_expected']} 上升节点{r['ascending_nodes']}")
    if r["passed"]:
        return head + " → 全部通过"
    lines = [head + f" → {len(r['errors'])} 项问题"]
    for e in dict.fromkeys((x["code"], x["message"]) for x in r["errors"]):
        lines.append(f"    [{e[0]}] {e[1]}")
    return "\n".join(lines)
