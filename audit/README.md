# 配置化审核系统 · 开发文档

本系统按 AGENT.md 第 9 条搭建，用于检验与交叉检验子代理产出的语言文字产物（本工作空间里是 12 册系统生物学树状问题册与一份总集）。核心原则：**词典、规则、规范、代码四者分离**，上下文丢失后按本文档即可恢复理解，不需重读历史对话。

## 一、为什么这样分层

早期版本把词表硬编码在 `_自检.py`、`_规范化.py`、`_润色.py` 三个脚本里，改一个词要改三处，且无法回答「当前生效的到底是哪套规则」。现改为：

| 层 | 文件 | 职责 | 改动谁 |
|---|---|---|---|
| 词典 | `lexicon/banned.csv` | 53 条硬性禁用词，按规格第六节分组，附替换词 | 加词只改这一行 |
| 词典 | `lexicon/bio_terms.csv` | 允许保留英文原名的生物学专业术语白名单，附中文 | 加术语只改这一行 |
| 规则 | `rules/structure.yaml` | 骨架阈值：H1、标题、缩进、层数、节点/叶下限、编号、问号、上升节点 | 改阈值只改这里 |
| 规则 | `rules/leaf_abstract.yaml` | 叶节点禁用的抽象词与只准出现在 L1–L4 的名称 | 加词只改这里 |
| 规则 | `rules/terminology.yaml` | 用语一致性：英文连接词、比喻标记、逻辑用词误用（AGENT.md 第 8 条） | 加规则只改这里 |
| 规范 | `specs/domains.yaml` | 12 册领域规格：册名、必须逐个命中的具名对象清单 | 加领域只加一节 |
| 契约 | `schema/config.schema.json` | 各 YAML 配置的最小结构 | 结构变更时改 |
| 契约 | `schema/report.schema.json` | 审核报告的结构 | 报告字段变更时改 |
| 代码 | `core.py` | 读取配置、解析树、执行规则、产出报告 | 加校验维度时改 |
| 壳 | `cli.py` | 参数化调用，中文提示 | 一般不需改 |

`core.py` 里没有任何硬编码词表或阈值；`cli.py` 里没有任何业务判断。要确认「现在生效的规则是什么」，跑 `python3 cli.py rules` 即可。

## 二、数据流

```
config.schema.json 校验
        ↓
YAML（structure / leaf_abstract / terminology / domains）
CSV（banned / bio_terms）
        ↓  core.load_config()  →  Config
        ↓
目标 md  →  core.parse()  →  Parsed（行、层级、编号、题面）
        ↓
core.check(Parsed, Config, 册号)  →  report dict
        ↓  jsonschema 按 report.schema.json 校验
        ↓
cli.py 呈现 / 落盘 json、csv
```

`check()` 的八个检查组依次是：骨架 → 编号 → 规模与问句 → 硬性禁用词 → 叶抽象词 → 具名对象 → 上升节点 → 用语一致性。任一组报错即 `passed=false`，报告列出 `code`、`message`、行号。

## 三、自动检查与人工复核的边界

自动检查覆盖：标题数量、H2/H3/H4、非列表正文、分隔线、表格、代码围栏、引用标记、编号唯一与前缀嵌套、同父递增、段数与层级一致、层数、节点数、叶数、问号结尾、禁用词、叶抽象词、抽象层名称在叶、具名对象字符串命中、上升节点层级与每分支条数、英文连接词、比喻标记、逻辑用词。

须人工复核的两项，规则文件里已声明但代码不判死：

- **具名对象判据**：删掉题面里的具名对象名后，问句若仍成立则不合格。自动侧只保证对象字符串命中，句式是否「挂得住」需读题面。
- **上升节点含至少两个对象名**：`structure.yaml` 的 `ascending_node.min_named_objects: 2`；自动侧只管层级与分支数。

这样设计是为了避免用字符串启发式误判专业文本。

## 四、命令行用法

在 `workspace/audit/` 下执行：

```bash
python3 cli.py check                          # 默认审 12 册 + 总集
python3 cli.py check --book A D --total      # 只审 A、D 与总集
python3 cli.py check --json reports/all.json --strict
python3 cli.py report --csv reports/summary.csv
python3 cli.py rules                         # 列出规则来源、阈值、分组计数
python3 cli.py rules --group 解题件           # 查看某组禁用词及替换
python3 cli.py domains --book E --verbose    # 查看某册具名对象清单
python3 cli.py schema                        # 校验配置自身
python3 cli.py normalize --book D            # 预览按词典替换（不写回）
python3 cli.py normalize --apply --book D    # 写回
```

`check --strict` 在有未通过项时返回退出码 1，可直接接进流水线。`python3 cli.py --help` 与各子命令 `--help` 均为中文提示。

## 五、扩展步骤

1. **加一个禁用词**：在 `lexicon/banned.csv` 追加一行 `词,分组,替换词,scope,enabled`；`enabled=0` 可临时停用。无需改代码。
2. **改验收阈值**：改 `rules/structure.yaml` 的 `nodes.min`、`leaves.min`、`depth` 等。
3. **加一类叶节点禁用词**：改 `rules/leaf_abstract.yaml` 的 `words`。
4. **加一册领域**：在 `specs/domains.yaml` 的 `books` 下加一节，写 `name` 与 `objects`；`core.BOOKS` 常量在 `cli.py` 顶部，若册号超出 A–L 需同步扩 `BOOKS` 与 `choices`。
5. **加一种校验维度**：在 `core.check()` 末尾追加检查组，用 `_err()` 记 `code`/`message`；报告结构若新增字段，同步改 `schema/report.schema.json`。
6. **换一套产物类型**（例如改审抽卡档案册）：新增 `rules/cards.yaml` 与 `lexicon/cards_banned.csv`，在 `core.py` 加一个 `check_cards()` 并在 `cli.py` 加子命令；现有规则文件不动。

## 六、回归结果

以 v2.1 交付的 12 册分册与总集为回归集，`python3 cli.py check` 输出 **13/13 通过**，统计与旧版 `_自检.py` 完全一致：12 册合计 2043 节点、1095 叶、5 层；总集单一 H1、2043 节点、1095 叶、38 条 L1 根、20 条 L2 上升节点（每分支至多一条）。

旧版三个脚本已移入 `workspace/skills/legacy/`，标注为历史版本，保留用于对照，不再作为验收依据。

## 七、上下文丢失后的恢复路径

1. 读工作空间根目录 `LOG.md`：第一行是固定提示句，其后是目录用途、版本关系、进度与交付统计。
2. 读本文件第一节，确认四层分离与「规则在哪」。
3. 跑 `python3 cli.py rules`：立刻看到当前生效的配置来源、阈值、词典分组计数。
4. 跑 `python3 cli.py check`：确认当前交付物是否仍全部通过。
5. 若要改规则，按第五节操作；改完先 `schema` 再 `check`。

三分钟内可恢复到可继续工作的状态，不依赖任何历史对话内容。
