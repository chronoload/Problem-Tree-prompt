#!/usr/bin/env python3
"""审核系统命令行外壳。

用法速查（在 workspace/audit/ 下执行）：

  python3 cli.py check                      # 默认审 12 册分册 + 总集
  python3 cli.py check --book A D --total  # 只审 A、D 两册与总集
  python3 cli.py check --json out.json --strict
  python3 cli.py report --csv summary.csv  # 汇总统计落盘
  python3 cli.py rules                     # 列出已加载规则、词典与来源
  python3 cli.py rules --group 解题件       # 按分组查看禁用词
  python3 cli.py domains --book E          # 查看某册具名对象清单
  python3 cli.py schema                    # 校验配置自身是否符合 JSON Schema
  python3 cli.py normalize --book D        # 预览按词典替换的结果（不写回）
  python3 cli.py normalize --apply --book D  # 写回替换结果

全部规则来自 ../ 下的 yaml/csv/json；本文件不含任何词表或阈值。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

import core

BOOKS = list("ABCDEFGHIJKL")


def cmd_check(a, cfg):
    if a.book:
        pairs = core.targets(cfg, a.book, a.total)
    else:
        pairs = core.targets(cfg, BOOKS, a.total if a.total else True)
    reports = [core.check(core.parse(path, cfg), cfg, book) for book, path in pairs]
    for r in reports:
        print(core.format_report(r))
    ok = sum(1 for r in reports if r["passed"])
    print(f"\n合计 {ok}/{len(reports)} 通过")
    if a.json:
        Path(a.json).write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入 {a.json}")
    if a.strict and ok != len(reports):
        sys.exit(1)


def cmd_report(a, cfg):
    pairs = core.targets(cfg, BOOKS, True)
    reports = [core.check(core.parse(path, cfg), cfg, book) for book, path in pairs]
    rows = [(r["target"], r["nodes"], r["leaves"], r["depth"], r["objects_hit"],
             r["objects_expected"], r["ascending_nodes"], len(r["errors"]), int(r["passed"]))
            for r in reports]
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["册", "节点", "叶", "层数", "对象命中", "对象应命中", "上升节点", "问题数", "通过"])
            w.writerows(rows)
        print(f"汇总表已写入 {a.csv}")
    if a.json:
        Path(a.json).write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入 {a.json}")
    branch = [r for r in rows if r[0] != "总集"]
    total_row = next((r for r in rows if r[0] == "总集"), None)
    print(f"分册合计 {len(branch)} 册 / {sum(r[1] for r in branch)} 节点 / "
          f"{sum(r[2] for r in branch)} 叶")
    if total_row:
        print(f"总集 {total_row[1]} 节点 / {total_row[2]} 叶（与分册同内容，不重复计入合计）")
    print(f"通过 {sum(r[8] for r in rows)}/{len(rows)} 项")


def cmd_rules(a, cfg):
    print("配置来源：")
    for k, v in cfg.sources.items():
        print(f"  {k:16s} {v}")
    print(f"\n结构阈值：层 {cfg.structure['depth']['min']}–{cfg.structure['depth']['max']}，"
          f"节点 ≥{cfg.structure['nodes']['min']}，叶 ≥{cfg.structure['leaves']['min']}，"
          f"缩进 {cfg.structure['body']['indent_spaces']} 空格")
    print(f"上升节点：只准 L{cfg.structure['ascending_node']['allowed_level']}，"
          f"每 L1 分支 ≤{cfg.structure['ascending_node']['max_per_l1_branch']}")
    groups = Counter(r["group"] for r in cfg.banned)
    print(f"\n禁用词典 {len(cfg.banned_words)} 条，分组：")
    for g, n in groups.items():
        print(f"  {g:8s} {n:3d} 条" + (f"  ← 当前查看" if a.group == g else ""))
    if a.group:
        print("  词 → 替换：")
        for r in cfg.banned:
            if r["group"] == a.group:
                print(f"    {r['word']:12s} → {r['substitution'] or '（无）'}")
    print(f"\n叶抽象词 {len(cfg.leaf_abstract['words'])} 条；"
          f"英文连接词 {len(cfg.terminology['forbid_en_connectors'])} 条；"
          f"术语白名单 {len(cfg.bio_terms)} 条；"
          f"领域规格 {len(cfg.domains['books'])} 册")


def cmd_domains(a, cfg):
    for b, spec in cfg.domains["books"].items():
        if a.book and b not in a.book:
            continue
        print(f"  {b} {spec['name']:24s} 对象 {len(spec['objects']):3d} 项"
              + ("" if not a.verbose else "\n    " + "、".join(spec["objects"][:12]) + " …"))


def cmd_schema(a, cfg):
    errs = core.validate_config(cfg)
    if errs:
        print("配置校验未通过：")
        for e in errs:
            print("  " + e)
        sys.exit(1)
    print("配置校验通过：4 份 YAML 符合 config.schema.json")
    sample = {"target": "A", "passed": True, "nodes": 100, "leaves": 60, "depth": 5,
              "objects_expected": 10, "objects_hit": 10, "ascending_nodes": 1, "errors": []}
    import jsonschema
    jsonschema.validate(sample, cfg.report_schema)
    print("报告样例通过：符合 report.schema.json")


def cmd_normalize(a, cfg):
    books = a.book or BOOKS
    total = 0
    for b in books:
        path = core.targets(cfg, [b], False)[0][1]
        raw = path.read_text(encoding="utf-8")
        new, applied = core.normalize_text(raw, cfg)
        total += len(applied)
        print(f"  {b}: 替换 {len(applied)} 处" + ("（未写回）" if not a.apply else "（已写回）"))
        if a.apply and new != raw:
            path.write_text(new, encoding="utf-8")
    print(f"合计 {total} 处；默认只预览，写回需 --apply")


def main():
    ap = argparse.ArgumentParser(
        prog="cli.py", description="系统生物学问题树配置化审核系统",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="审核问题树；默认 12 册 + 总集")
    p.add_argument("--book", nargs="*", choices=BOOKS, help="指定册号，如 --book A D")
    p.add_argument("--total", action="store_true", help="追加总集")
    p.add_argument("--json", help="报告落盘路径")
    p.add_argument("--strict", action="store_true", help="有未通过项时退出码 1")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("report", help="汇总统计")
    p.add_argument("--csv", help="汇总表路径")
    p.add_argument("--json", help="完整报告路径")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("rules", help="列出已加载规则、词典与来源")
    p.add_argument("--group", help="查看某个禁用词分组")
    p.set_defaults(func=cmd_rules)

    p = sub.add_parser("domains", help="列出领域规格与具名对象清单")
    p.add_argument("--book", nargs="*", choices=BOOKS)
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_domains)

    p = sub.add_parser("schema", help="校验配置自身")
    p.set_defaults(func=cmd_schema)

    p = sub.add_parser("normalize", help="按词典替换禁用词，默认只预览")
    p.add_argument("--book", nargs="*", choices=BOOKS)
    p.add_argument("--apply", action="store_true", help="写回文件")
    p.set_defaults(func=cmd_normalize)

    a = ap.parse_args()
    cfg = core.load_config()
    a.func(a, cfg)


if __name__ == "__main__":
    main()
