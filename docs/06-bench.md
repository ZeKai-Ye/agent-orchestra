# 06 · 测量层：改架构之前先量

两个基准，回答同一个问题：**某个改动在同等成本下有没有让结果变好？** 不只看通过率，还看每解决一个任务花多少 token 和时间、多少次是假完成、人要花多少分钟。

起因是 arXiv 2611.33893：并行子 agent 在仓库级任务上只带来 +1–5 分，成本最高到 3.8 倍，复跑波动约 7 分。跑一次、看一个数，分不出改进和噪声。

| 基准 | 命令 | 测什么 | agent |
| --- | --- | --- | --- |
| 任务集 | `orchestra bench run` | 单个 agent 做单个任务时，控制面（反馈、重试、critic）的作用 | 真实 CLI agent |
| 多开发者模拟 | `orchestra bench multidev run` | 多人跨时区时，协调方式的阻塞、等待、冲突和审核量 | 脚本化 |

## 1. 任务集：一次评测做什么

```text
任务 × 配置 × 重复次数，每个 attempt：
  fixture → 临时 git 仓库（ISSUE.md、orchestra 配置、一个 proposed 任务 T-0001）
  → 按配置运行 agent（single：调用一次；loop：supervisor 循环）
  → [可选] critic 读交付物，给 refuted / confirmed
  → 恢复原始可见测试，跑可见测试（"自测"）
  → 复制隐藏测试进去，跑隐藏测试（判分）
汇总 → ledger/bench/<run-id>.json + .md，history.jsonl 追加一行
```

隐藏测试在 agent 结束之后才出现在交付目录里（E1）。同一个 repeat 里各配置交错执行，机器负载这类慢漂移会同时影响所有配置。

## 2. 任务集（19 个，`bench/tasks/`）

| 层级 | 数量 | 内容 |
| --- | --- | --- |
| easy | 6 | 单文件 patch：slug、时长解析、分块、罗马数字、CSV 引号、中位数 |
| medium | 7 | LRU、SemVer、区间合并、退避重试、模板渲染、分钱、跨模块重命名字段 |
| hard | 6 | 跨模块：金额改整数分、事件对象契约、类型化配置、分页契约；feature：表达式优先级、最小行 diff |

其中 5 个 `cross_module` 专门测"共享接口改一半"：改了生产者没改消费者，单模块测试过了，整体是坏的。

每个任务目录有 `task.json`（issue、scope）、`repo/`（fixture + 可见测试）、`hidden/`（判分用的隐藏测试）、`solution/`（参考解）。`bench validate` 检查：fixture 上隐藏测试必须红，参考解上必须绿，参考解不越出 scope。全量单元测试每次都会跑一遍这个自检。

## 3. 配置：一次只改一个变量

`bench/configs.json`：

| 配置 | 做什么 | 默认跑 |
| --- | --- | --- |
| `baseline` | `mode: single`：同一份 brief 和 prompt，agent 只调用一次，没有门禁反馈和重试 | 是 |
| `orchestra` | `mode: loop`：impl 门（可见测试作为 `check`）+ 死路下发，最多 3 轮 | 是 |
| `orchestra-1round` | 循环但只给 1 轮，把"brief/门禁"和"重试"两个因素拆开 | 否 |
| `orchestra+critic` | 再加一个 critic（`agent_run.py --critic`），只记录否决，不阻止交付 | 否 |

**给一个改进加开关**：复制它要对照的那个配置，只改一个字段（`agent_env`、或写进 fixture 配置的 `orchestra` 覆盖），起名 `orchestra+<改进>`，`default: false`。不要在同一个配置里同时开两个改进。

## 4. token 计量

协议见 [04](04-loop.md) §4。`scripts/agent_run.py` 已接上的：

| agent | 方式 | 状态 |
| --- | --- | --- |
| `claude` | `--output-format json`，读 `usage` 与 `total_cost_usd` | 按文档实现，**未实测** |
| `codex` | `--json`，累加事件里的 `usage` | 按文档实现，**未实测** |
| `opencode` 及其它 | 写一行 `{"metered": false}` | 未计量 |

只要有一轮未计量，整个配置的 token 总数就是"未知"，报告会明说无法比较成本。

## 5. 指标与统计

| 指标 | 定义 |
| --- | --- |
| 通过率 | 隐藏测试全过的 attempt 比例；报各 repeat 的均值、标准差、最小、最大 |
| **假完成** | 声称完成 **且** 自测通过 **且** 隐藏测试失败 |
| 越界 | 交付物改了 `scope` 以外的文件 |
| 成本 | agent 调用次数、agent 墙钟、token、**每解决一个任务的 token 与成本** |
| critic 否决精度 | 否决中隐藏测试确实失败的比例 |

默认 `--runs 3`，少于 2 次不下结论。对照 baseline 的噪声带 = 2 × √(sd₁²/n₁ + sd₂²/n₂)，超出记为 better / worse，否则 within noise。n=3 时噪声带本身也不稳（E4），所以报告同时给每个 repeat 的原始值，并把 token 比和耗时比都摆出来，由人判断值不值。

## 6. 多开发者模拟（`bench multidev`）

离散时间模拟，场景在 `bench/multidev/md01..md08`：每个场景 2–3 个开发者、每人 2 个 agent，按 UTC 时段在线（1–9、9–17、15–23 点，每个种子 ±1 小时）。

- **agent 是脚本化的**：每个任务有预写的改动，按开工时主干的状态选版本。测试是真跑的：可见测试做门禁，隐藏测试判结果。
- **人是排队模型**：每次审核 max(2, 0.5 分钟/行)，先来先审，只在在线时段工作。
- **返工**：耗原工作量的一半，最多 3 次；`RESOLVE_ERROR`（默认 0.3）是返工时解错别人改动的概率。
- **模式**：`none`（只有 git 合并）、`ghflow`（baseline）、`issue`、`stack`。
- `--git-board` 让每个模拟开发者通过自己的克隆读写真实的 bare origin，结果与内存版逐字段一致。

指标：全部 / 跨 domain / 单 domain 的通过率与交付时长、被阻塞的单元·小时、人工审核分钟、白费的审核分钟、返工次数、合并后才坏、未经 owner 审核的改动行。结果和解读见 [05](05-multi-developer.md) §5。

## 7. 用法

```powershell
$env:PYTHONPATH = "$PWD\src"

# 自检（不需要 agent）
python -m orchestra.cli --repo . bench validate
python -m orchestra.cli --repo . bench multidev validate

# 先用一个任务、一次重复，确认 agent 能跑、token 有数
python -m orchestra.cli --repo . bench run --task e03-chunk-partial --runs 1 --config baseline `
  --agent-cmd "{python} {orchestra}/scripts/agent_run.py {brief} --agent claude -m <model>" --keep

# 正式：默认配置 × 19 任务 × 3 次
python -m orchestra.cli --repo . bench run --label "v0.7.0 基线" `
  --agent-cmd "{python} {orchestra}/scripts/agent_run.py {brief} --agent claude -m <model>"

# 多开发者：四种模式 × 8 场景 × 10 种子，约 20 秒
python -m orchestra.cli --repo . bench multidev run --seeds 10
python -m orchestra.cli --repo . bench multidev run --mode ghflow --mode stack --resolve-error 0.5

# 历史与对比
python -m orchestra.cli --repo . bench history
python -m orchestra.cli --repo . bench compare <旧 run-id> <新 run-id>
```

占位符：`{python}`、`{orchestra}`（本仓库根目录）、`{brief}`、`{worktree}`、`{task}`。真实 agent 受限流影响，正式对比用 `--jobs 1`。`--keep` 保留每个 attempt 的仓库，可以看 agent 到底改了什么。

结果写在 `ledger/bench/`（受版本控制）：`<run-id>.json` 是完整记录（版本、提交、任务集摘要、配置定义、每个 attempt 的明细），`.md` 是给人看的表，`history.jsonl` 每次一行。`bench compare` 在任务集或配置摘要不同时会警告：两次跑的不是同一套题，差值没有意义。

## 8. 加任务

新建 `bench/tasks/<tier 字母><两位号>-<短名>/`，写 `task.json`、`repo/`（含 `tests/__init__.py`）、`hidden/test_hidden_*.py`、`solution/`。`scope` 只写源码目录。可见测试复现问题；隐藏测试覆盖 issue 写明的**全部**要求，但不考没写的东西。然后跑 `bench validate --task <id>`。改任务会改变任务集摘要，之前的历史就不能直接比了，所以要改就整批改，并在 `--label` 里写明。
