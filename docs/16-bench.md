# 16 · 基准评测：改架构之前先量

`orchestra bench` 回答一个问题：**某个改动（handoff、critic 证据、`require_red`、接口归属……）在同等成本下有没有让结果变好？** 不是看通过率涨没涨，而是看"每解决一个任务花多少 token 和时间"、"多少次是假完成"、"critic 的否决是不是真打中了问题"。

起因是 arXiv 2611.33893：并行子 agent 在仓库级任务上只带来 +1–5 分，成本最高到 3.8 倍，复跑波动约 7 分。跑一次、看一个数，分不出改进和噪声。

## 1. 一次评测做什么

```text
任务 × 配置 × 重复次数
  每个 attempt：
    fixture → 临时 git 仓库（ISSUE.md、orchestra 配置、一个 proposed 任务 T-0001）
    → 按配置运行 agent（single：调用一次；loop：supervisor 循环）
    → 快照交付的 worktree
    → [可选] critic 读交付物，给 refuted / confirmed
    → 恢复原始可见测试，跑可见测试（"自测"）
    → 复制隐藏测试进去，跑隐藏测试（判分）
  汇总 → ledger/bench/<run-id>.json + .md，history.jsonl 追加一行
```

**隐藏测试在 agent 结束之后才出现在交付目录里**，agent 运行时它们只在 `bench/tasks/<id>/hidden/`（不在 attempt 仓库里，见 §8 E1）。

同一个 repeat 里各配置交错执行（r1 的 baseline、orchestra，再 r2……），机器负载、限流这类慢漂移会同时影响所有配置，而不是只影响最后跑的那个。

## 2. 任务集（19 个，`bench/tasks/`）

| 层级 | 数量 | 内容 |
| --- | --- | --- |
| easy | 6 | 单文件 patch：slug、时长解析、分块、罗马数字、CSV 引号、中位数 |
| medium | 7 | LRU、SemVer 优先级、区间合并、退避重试（feature）、模板渲染、分钱、**跨模块重命名字段** |
| hard | 6 | **跨模块**：金额改整数分、事件对象契约、类型化配置、分页契约；feature：表达式优先级、最小行 diff（有性能要求） |

按类型：patch 11、feature 3、cross_module 5。cross_module 任务专门测论文里的**耦合失败**：共享接口改一半（改了生产者没改消费者、兼容旧数据忘了）——单模块测试过了，整体是坏的。

每个任务的目录：

```text
bench/tasks/<id>/
  task.json      id、title、tier、kind、issue（agent 看到的问题描述）、scope（允许改的路径）
  repo/          fixture：源码 + 可见测试 tests/（agent 看得到，通常复现了报告的 bug）
  hidden/        隐藏测试 test_hidden_*.py（agent 看不到，判分用，比可见测试严格）
  solution/      参考解（覆盖到 repo 上）；只给 validate 用，不进 attempt
```

`orchestra bench validate` 对每个任务检查：fixture 上隐藏测试**必须红**、参考解上隐藏测试与可见测试**必须绿**、参考解不越出 scope。一个已经绿的隐藏测试分不出"修了"和"没修"；参考解都过不了的隐藏测试会把所有 agent 都判错。`tests/test_bench.py` 每次全量测试都会跑一遍。

## 3. 配置：一次只改一个变量

`bench/configs.json`：

| 配置 | 做什么 | 默认跑 |
| --- | --- | --- |
| `baseline` | `mode: single`：同一份 brief 和 prompt，agent 只调用一次，没有门禁反馈、没有重试 | 是 |
| `orchestra` | `mode: loop`：当前的 supervisor 循环，impl 门（可见测试作为 `check` 验收）+ 死路下发，最多 3 轮 | 是 |
| `orchestra-1round` | 循环但只给 1 轮：把"brief/门禁"和"重试"两个因素拆开 | 否 |
| `orchestra+critic` | `orchestra` 再加一个 critic（`agent_run.py --critic`），**只记录否决，不阻止交付** | 否 |

字段：`mode`、`max_rounds`、`critic`（true：用同一个 agent 命令加 `--critic`）、`critic_cmd`、`agent_cmd`、`agent_env`（给适配器的特性开关）、`orchestra`（写进 fixture 的 `config/orchestra.toml` 的覆盖，例如 `{"roadmap": {"require_red": true}}`）、`default`。

**给一个改进加开关的做法**：复制它要对照的那个配置，只改一个字段，起名 `orchestra+handoff` 之类，`default: false`。改进本身在 orchestra 代码里实现，开关读 `orchestra.toml` 或 agent 环境变量。不要在同一个配置里同时开两个改进。

baseline 与 orchestra 用的是同一个 agent 命令、同一份 prompt（`scripts/agent_run.py` 从 brief 生成），区别只在控制面。

## 4. token 计量（O1 的前提）

文件协议，见 `src/orchestra/usage.py`：

- 每轮 agent 启动前，runner 设置 `ORCHESTRA_USAGE_FILE`，路径在 worktree 外（`.orchestra/usage/`）。
- agent 或其适配器往里追加 JSON 行：`input_tokens`、`output_tokens`、`cache_read_tokens`、`cache_write_tokens`、`cost_usd`、`model`，都可选。
- 一轮结束后 runner 求和，写进 `agent.finished` 事件的 `usage` 字段，loop 的 summary 也带总数，`report` 的时间线会显示 token。
- **什么都没写 = 未计量**，记为 `metered: false`、总数 `None`，绝不记为 0。只要有一轮未计量，整个配置的 token 总数就是"未知"，报告会明说无法比较成本。

`scripts/agent_run.py` 已接上的：

| agent | 方式 | 状态 |
| --- | --- | --- |
| `claude` | 加 `--output-format json`，读 `usage` 与 `total_cost_usd` | 按 CLI 文档实现，**未在本机实测** |
| `codex` | 加 `--json`，累加事件里的 `usage` | 按 CLI 文档实现，**未在本机实测** |
| `opencode`、`gemini`、其它 | 写一行 `{"metered": false}` | 未计量 |

第一次用真实 agent 跑之前，先跑一个任务看 `usage` 是不是有数（§7 的命令）。

## 5. 指标

| 指标 | 定义 |
| --- | --- |
| 通过率 | 隐藏测试全过的 attempt ÷ 该 repeat 的任务数；报各 repeat 的均值、标准差、最小、最大 |
| 隐藏测试比例 | 每个 attempt 隐藏测试通过数 ÷ 总数的平均（部分得分，辅助看） |
| 自测通过率 | 恢复原始可见测试后，可见测试通过的比例（agent 改了测试也没用） |
| 声称完成 | single：agent 退出码 0；loop：任务到达 `review` |
| **假完成** | 声称完成 **且** 自测通过 **且** 隐藏测试失败；报次数和占"声称完成"的比例 |
| 越界 | 交付物改了 `scope` 以外的文件（single 模式没有 scope 门，这一项才有意义） |
| agent 调用次数 | 每个 attempt 实际启动 agent 的次数（loop 的轮数） |
| 耗时 | agent 阶段的墙钟秒数（不含建仓库与判分），以及 attempt 总墙钟 |
| token / 成本 | 总数、平均、**每解决一个任务的 token 与成本** |
| critic 否决精度 | 否决中隐藏测试确实失败的比例（命中 ÷ 否决）；召回 = 命中 ÷ critic 审过的失败交付 |

## 6. 统计与对照

- 默认 `--runs 3`。少于 2 次时报告不下结论（"unknown"）。
- 对照 baseline（默认是第一个 single 配置，可用 `--baseline` 指定）：通过率差值，噪声带 = 2 × √(sd₁²/n₁ + sd₂²/n₂)。差值超出噪声带记为 better / worse，否则 within noise。这是粗略的判断，n=3 时噪声带本身也不稳，所以报告同时给出每个 repeat 的原始值。
- 同时给 token 比和耗时比：+3 分但 3 倍 token 是不是值得，由人判断，报告把两边都摆出来。

## 7. 用法

```powershell
$env:PYTHONPATH = "$PWD\src"

# 任务集自检（不需要 agent）
python -m orchestra.cli --repo . bench validate
python -m orchestra.cli --repo . bench list

# 先用一个任务、一次重复，确认 agent 能跑、token 有数
python -m orchestra.cli --repo . bench run --task e03-chunk-partial --runs 1 --config baseline `
  --agent-cmd "{python} {orchestra}/scripts/agent_run.py {brief} --agent claude -m <model>" --keep

# 正式：默认配置（baseline + orchestra）× 19 任务 × 3 次
python -m orchestra.cli --repo . bench run --label "v0.7.0 基线" `
  --agent-cmd "{python} {orchestra}/scripts/agent_run.py {brief} --agent claude -m <model>"

# 只跑跨模块任务，加 critic
python -m orchestra.cli --repo . bench run --kind cross_module --config baseline --config orchestra+critic --agent-cmd "..."

# 历史与对比
python -m orchestra.cli --repo . bench history
python -m orchestra.cli --repo . bench compare <旧 run-id> <新 run-id>
```

占位符：`{python}`（当前解释器）、`{orchestra}`（本仓库根目录）、`{brief}`、`{worktree}`、`{task}`。`--jobs N` 并行跑 attempt；真实 agent 受限流影响时，并行会让耗时不可比，正式对比建议 `--jobs 1`。

`--keep` 保留每个 attempt 的仓库（`--workdir` 指定位置），可以看 agent 到底改了什么。

## 8. 结果怎么保存

- `ledger/bench/<run-id>.json`：完整记录——元数据（orchestra 版本、提交、源码是否有未提交改动、任务集摘要、每个配置的摘要与完整定义、agent 命令、主机）、每个 attempt 的明细（轮次、门禁失败步骤、usage、改了哪些文件、critic 结论）、汇总与对照。
- `ledger/bench/<run-id>.md`：给人看的表。
- `ledger/bench/history.jsonl`：每次运行一行，跨版本比较用。`bench compare` 会在任务集摘要或配置摘要不同时警告：两次跑的不是同一套题，差值没有意义。

`ledger/` 是受版本控制的，评测结果和任务账簿一样可以提交、评审。

## 9. 加任务

1. 新建 `bench/tasks/<tier 字母><两位号>-<短名>/`，写 `task.json`、`repo/`（含 `tests/__init__.py`）、`hidden/test_hidden_*.py`、`solution/`。
2. `scope` 只写源码目录，不要包含 `tests`。
3. 可见测试复现报告的问题；隐藏测试覆盖 issue 里写明的**全部**要求，但不要考 issue 没写的东西。
4. 跑 `bench validate --task <id>`。
5. 改任务会改变任务集摘要，之前的历史就不能和之后的直接比了。所以任务集应该少改；要改就整批改，并在 `--label` 里写明。

## 10. 多开发者模拟（`bench multidev`）

另有一个独立的基准，测多个开发者、各带几个 agent、跨时区异步工作时协调方式的代价：`orchestra bench multidev validate|run`，场景在 `bench/multidev/`，结果同样写进 `ledger/bench/`。它的 agent 是脚本化的，人是一个排队模型（审核时间 ∝ 改动行数），用来比较 `none` / `ghflow`（GitHub flow + CODEOWNERS + 合并队列，baseline）/ `issue` / `stack` / `split`。设计、判定规则和结果见 [17](17-multi-developer-directions.md) §7.3、§9 与 §10，局限见 [00](00-limitations.md) E7–E9。

## 边界

见 [00](00-limitations.md) E1–E6。
