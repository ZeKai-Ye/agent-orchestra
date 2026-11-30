# agent-orchestra

**English** | [中文](#中文)

A coordination control plane for several developers who each run many CLI coding agents (Claude Code, Codex, OpenCode, …) against one repository. Each developer reviews and approves their own agents' results; agents of different developers must never conflict. It does not run models or implement an agent loop: it hands out path reservations, admits or refuses work, judges each diff mechanically, and requires signatures from the right people.

---

## English

### Architecture in one page

```text
 developer A's machine                     developer B's machine
 agents → loop → gates                     (same)
 ledger (JSON) · leases (SQLite)
            │  git fetch / push --force-with-lease
            ▼
   shared origin:  main  +  refs/orchestra/board  (task ids, path reservations, issues, signed approvals)
```

| Layer | Question it answers | Code |
| --- | --- | --- |
| Cross-developer | Who is changing what across machines; ids that never collide; who signed | `board.py`: one git ref, compare-and-swap on the whole table |
| Single machine | N agents of one developer: no overlap, failures handed back with a reason, a kill switch | `ledger.py`, `leases.py`, `store.py`, `runner.py`, `loop.py` |
| Judge | When a diff counts as delivered | `gates.py`, `policy.py`, `acceptance.py` |
| Measurement | Whether an architecture change helps, and at what cost | `bench.py`, `multidev.py`, `report.py` |

Cross-domain work is published as an **issue** that blocks only the paths it declares; work it blocks may **stack** on it once its change has passed the gate. In a simulation with pre-registered rules, issue + stack beat GitHub flow + CODEOWNERS + merge queue: pass rate 0.931 vs 0.879, review minutes 136 vs 274, lead time within noise. The agents in that simulation are scripted and the human is a queue model. Details: [docs/05](docs/05-multi-developer.md).

Full architecture: [docs/01-architecture.md](docs/01-architecture.md).

### What it cannot do (the ones that matter most)

Full ranked list: [docs/00-limitations.md](docs/00-limitations.md).

- **The board is not wired into the loop yet** (D7). The cross-developer guarantees hold only when you use `orchestra board ...` by hand.
- **It is not a sandbox.** Agents and the control plane run as the same OS user. Run untrusted models only in a disposable VM or container.
- **Gates execute agent-written code**, with `shell=True` and a scrubbed environment.
- **Passing gates does not mean the change is correct.** It proves the configured commands exit 0, the diff stayed inside its lease and the risk class was handled.
- **No real-agent baseline yet.** Both benchmarks exist; neither has a recorded run with a real agent.

### Quick start

Requirements: Python 3.11+ and git. No third-party dependencies.

```powershell
$env:PYTHONPATH = "<path-to-agent-orchestra>\src"
cd <your-project>
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"     # commit first, or the first gate counts it as out of scope
# a signed intent is required before anything can merge: ledger/intents/I-0001.md with "signed: true"

python -m orchestra.cli --repo . task new --title "Fix null pointer in config loading" `
  --paths src/core --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_config|empty-config case passes"
python -m orchestra.cli --repo . loop --once `
  --agent-cmd "python <path-to-agent-orchestra>\scripts\agent_run.py {brief} -m <model id>"
python -m orchestra.cli --repo . merge --task T-0001     # merge gate, then fast-forward if T0
```

Running several agents, multiple developers, troubleshooting: [docs/07-operations.md](docs/07-operations.md).

### Exit codes are the contract

`0` passed · `1` rejected · `2` usage error · `3` conflict (lease or board reservation) · `4` signature required · `5` admission refused, with a `reason` · `6` infrastructure fault, not a verdict.

### Tests

```powershell
powershell -File .\scripts\verify.ps1
# or
$env:PYTHONPATH = "$PWD\src"; python -m unittest discover -s tests -t .
```

146 tests, passing on Linux (Python 3.13). The signature tests need `ssh-keygen` and are skipped without it.

### Layout

```text
src/orchestra/     the control plane (stdlib only)
scripts/, tools/   agent_run.py (brief → prompt → CLI agent), local-fleet.ps1, verify.ps1, reference adapter
tests/             unittest against real temporary git repositories
bench/             19 tasks with hidden tests (bench/tasks), multi-developer scenarios (bench/multidev)
docs/              architecture and its layers (map: docs/README.md)
adr/               frozen decisions
config/, ledger/   this repository's own config, tasks and benchmark results
```

Release history: [CHANGELOG.md](CHANGELOG.md). Plans: [ROADMAP.md](ROADMAP.md). Contribution rules: [CONTRIBUTING.md](CONTRIBUTING.md). Status: in development, v0.7.0. License: MIT.

---

## 中文

[English](#english) | **中文**

多个开发者各自带一队 CLI coding agent（Claude Code、Codex、OpenCode……）在同一个仓库上开发时的协调控制面。每个开发者独立审核、批准自己 agent 的结果，不同开发者的 agent 之间不能冲突。它不跑模型、不写 agent 循环，只负责发路径预留、准入、对每个 diff 做机械判定，并要求该签字的人签字。

### 一页看懂架构

```text
 开发者 A 的机器                            开发者 B 的机器
 agent → loop → 门禁                       （同样）
 账簿（JSON）· 租约（SQLite）
            │  git fetch / push --force-with-lease
            ▼
   共享 origin：main + refs/orchestra/board（任务号、路径预留、issue、签名审批）
```

| 层 | 回答的问题 | 代码 |
| --- | --- | --- |
| 跨开发者 | 不同机器上谁在改哪里、任务号不撞、谁签了字 | `board.py`：一个 git ref，整表 CAS |
| 单机 | 一个开发者的 N 个 agent 不互踩、失败带原因交回、能随时停 | `ledger.py`、`leases.py`、`store.py`、`runner.py`、`loop.py` |
| 裁判 | 一个 diff 凭什么算交付 | `gates.py`、`policy.py`、`acceptance.py` |
| 测量 | 一个架构改动有没有用、花了多少 | `bench.py`、`multidev.py`、`report.py` |

跨 domain 的工作发成 **issue**，只阻塞它声明的路径；被挡住的任务可以在 issue 的改动过门禁后**叠加（stack）**在它上面开工。在一个事先定好判定规则的模拟里，issue + stack 超过了 GitHub flow + CODEOWNERS + 合并队列：通过率 0.931 对 0.879，审核分钟 136 对 274，交付时长在噪声内。模拟里的 agent 是脚本化的，人是排队模型。详见 [docs/05](docs/05-multi-developer.md)。

完整架构：[docs/01-architecture.md](docs/01-architecture.md)。

### 它做不到什么（最重要的几条）

完整清单按风险排序：[docs/00-limitations.md](docs/00-limitations.md)。

- **board 还没接进 loop**（D7）。跨开发者的保证只在手动用 `orchestra board ...` 时成立。
- **它不是沙箱。** agent 和控制面是同一个 OS 用户。不可信模型只能在一次性虚拟机或容器里跑。
- **门禁会执行 agent 写的代码**，`shell=True`，只剥了环境变量里的凭据。
- **门禁通过不等于改对了。** 它证明的是：配置的命令退出 0、diff 没越出租约、风险档位已处理。
- **还没有真实 agent 的基线。** 两个基准都在，都还没用真实 agent 跑过。

### 快速开始

环境：Python 3.11+、git，零第三方依赖。

```powershell
$env:PYTHONPATH = "<agent-orchestra 路径>\src"
cd <你的项目>
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"     # 先提交，否则第一个门把它算成越界
# 合并前必须有已签字的 intent：ledger/intents/I-0001.md，写 "signed: true"

python -m orchestra.cli --repo . task new --title "修复配置加载的空指针" `
  --paths src/core --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_config|空配置用例通过"
python -m orchestra.cli --repo . loop --once `
  --agent-cmd "python <agent-orchestra 路径>\scripts\agent_run.py {brief} -m <模型 id>"
python -m orchestra.cli --repo . merge --task T-0001     # 跑 merge 门，T0 则 fast-forward
```

并行多个 agent、多人协作、故障处置：[docs/07-operations.md](docs/07-operations.md)。

### 退出码即契约

`0` 通过 · `1` 拒绝 · `2` 用法错误 · `3` 冲突（租约或 board 预留）· `4` 需要签字 · `5` 准入拒绝，带 `reason` · `6` 基础设施故障，不判负。

### 测试

```powershell
powershell -File .\scripts\verify.ps1
# 或
$env:PYTHONPATH = "$PWD\src"; python -m unittest discover -s tests -t .
```

146 个用例，在 Linux（Python 3.13）上通过。签名用例需要 `ssh-keygen`，没有时跳过。

### 目录

```text
src/orchestra/     控制面本体（只用标准库）
scripts/, tools/   agent_run.py（brief → prompt → CLI agent）、local-fleet.ps1、verify.ps1、参考适配器
tests/             unittest，用真实的临时 git 仓库
bench/             19 个带隐藏测试的任务（bench/tasks）、多开发者场景（bench/multidev）
docs/              架构和它的各层（地图：docs/README.md）
adr/               已冻结的决策
config/, ledger/   本仓库自己的配置、任务和基准结果
```

版本历史：[CHANGELOG.md](CHANGELOG.md)。计划：[ROADMAP.md](ROADMAP.md)。贡献规则：[CONTRIBUTING.md](CONTRIBUTING.md)。状态：开发中，v0.7.0。许可证：MIT。
