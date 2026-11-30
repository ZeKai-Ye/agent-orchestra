# agent-orchestra

**English** | [中文](#中文)

A coordination control plane for running many CLI coding agents (Claude Code, Codex, OpenCode, …) against one repository. It does not run models or implement an agent loop. It hands out path leases, admits or refuses work, runs mechanical gates on each diff, and requires a human-signed token for irreversible changes.

多个 CLI coding agent 在同一仓库并发开发时的协调控制面：不跑模型、不写 agent 循环，只负责发路径租约、准入、对每个 diff 跑机械门，并要求不可逆改动必须带人签令牌。

---

## English

### Read this first: what it cannot do

The full list, ranked by risk, is in [docs/00-limitations.md](docs/00-limitations.md). The ones that matter most:

- **It is not a sandbox.** Agents and the control plane run as the same OS user. An agent can edit the SQLite state, the task ledger and even the intent files directly, read `~/.ssh` and your cloud CLI config, and reach the network. Only environment variables are scrubbed. **Run untrusted models only in a disposable VM or container.**
- **Gates execute agent-written code.** Gate commands and `check` acceptance criteria run with `shell=True` on your machine; the limits are a 1800 s timeout and the scrubbed environment.
- **Passing gates does not mean the change is correct.** Gates prove that the configured commands exit 0, the diff stayed inside its lease, the risk class was handled, and the commit carries a `Task-Id`. `judge` criteria are only checked for "evidence was declared", never verified.
- **Signatures are weak.** Approval tokens use a symmetric HMAC key that the same OS user can read; an intent is "signed" by writing `signed: true` in its front-matter.
- **Single host, single repository, Windows-first.** One SQLite file; concurrency is tested with 8 processes, not 50; the fleet scripts are PowerShell only.
- **No merge queue, no auto-merge.** The loop stops at `review`. After the first parallel branch merges, the rest need a manual rebase.
- **Many designed metrics are not collected.** Rollback rate, escape rate, reviewer dissent and sign-off latency have no event source yet; budgets count abstract units, not tokens or money.

### What it does guarantee

Each of these has a test; the full list of 14 invariants is in [docs/03 §5](docs/03-data-model-and-protocol.md).

- At most one write lease per path at a time (8 processes racing for one path: exactly 1 wins).
- Admission refusals (WIP, budget, per-holder limit, cooldown) are atomic: with a WIP limit of 2 and 8 concurrent claims, exactly 2 succeed.
- A diff outside the task's leased paths is rejected, measured from the fork point.
- A T2 change (irreversible, or touching gate config or critical paths) fails without a single-use token bound to that exact diff.
- A failed round never leaks into the next one; attempt budgets end in `escalated`, not infinite retries.
- A disconnected agent's task is held for it during a grace period, then becomes reassignable.

### Quick start

Requirements: Python 3.11+ and git. No third-party dependencies. Run from source with `PYTHONPATH`, or `pip install -e .` for an `orchestra` command.

```powershell
$env:PYTHONPATH = "<path-to-agent-orchestra>\src"
cd <your-project>
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"     # commit first, or the first gate counts it as out of scope

# A signed intent is required before anything can merge:
#   ledger/intents/I-0001.md  ->  ---  signed: true  author: you  ---

python -m orchestra.cli --repo . task new --title "Fix null pointer in config loading" `
  --paths src/core --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_config|empty-config case passes"

# One supervised round with your agent (absolute path: the worktree checks out main)
python -m orchestra.cli --repo . loop --once `
  --agent-cmd "python <path-to-agent-orchestra>\scripts\agent_run.py {brief} -m <model id>"

# Review, then run the merge gate in the task's worktree
python -m orchestra.cli --repo . gate run --task T-0001 --stage merge --worktree .orchestra/worktrees/T-0001
python -m orchestra.cli --repo . stop                 # kill switch: exit before the next round
```

Running several agents in parallel: [docs/14-local-fleet.md](docs/14-local-fleet.md). Autonomous rounds driven by a roadmap queue: [docs/11-rounds.md](docs/11-rounds.md). Outside contributors via signed git refs: [docs/12-join.md](docs/12-join.md).

### Exit codes are the contract

| Code | Meaning |
| --- | --- |
| `0` | passed |
| `1` | rejected |
| `2` | usage error |
| `3` | lease conflict |
| `4` | human sign-off required |
| `5` | admission refused, with a machine-readable `reason` |
| `6` | infrastructure fault: not a verdict, not charged to the attempt budget |

### Layout

```text
src/orchestra/     the control plane (stdlib only): cli, ledger, leases, store, policy, gates, runner, loop, …
tools/, scripts/   reference adapter, agent_run.py, local-fleet.ps1, verify.ps1
tests/             unittest against real temporary git repositories
bench/             benchmark suite: 19 tasks with hidden tests, configs.json (docs/16-bench.md)
bench/multidev/    multi-developer scenarios for `bench multidev`: issue vs split (docs/17 §9)
docs/              limitations, design, implementation log, runbooks (map: docs/README.md)
adr/               frozen decisions
config/            this repository's own config: it is managed by itself
ledger/, roadmap/  this repository's own tasks, intents and roadmap queue
```

### Tests

```powershell
powershell -File .\scripts\verify.ps1
# or
$env:PYTHONPATH = "$PWD\src"; python -m unittest discover -s tests -t .
```

169 tests, passing on Linux (Python 3.13); the 156 from v0.7.0 also on Windows. 9 signature tests need `ssh-keygen` and are skipped without it.

### Documentation

Start with [docs/00-limitations.md](docs/00-limitations.md), then the map in [docs/README.md](docs/README.md). Before changing the architecture, measure it: `orchestra bench` ([docs/16-bench.md](docs/16-bench.md)). Release history is in [CHANGELOG.md](CHANGELOG.md), plans in [ROADMAP.md](ROADMAP.md), contribution rules in [CONTRIBUTING.md](CONTRIBUTING.md).

`release/agent-orchestra-0.5.1/` predates the v0.7.0 security fixes. Do not redistribute it.

Status: in development, v0.7.0. License: MIT, see [LICENSE](LICENSE).

---

## 中文

[English](#english) | **中文**

### 先看局限：它做不到什么

按风险排序的完整清单在 [docs/00-limitations.md](docs/00-limitations.md)。最重要的几条：

- **它不是沙箱。** agent 与控制面是同一个 OS 用户。agent 可以直接改 SQLite 状态、任务账簿甚至 intent 文件，可以读 `~/.ssh` 和云 CLI 配置，可以联网。只有环境变量会被剥掉。**不可信模型只能在一次性虚拟机或容器里跑。**
- **门禁会执行 agent 写的代码。** 门禁命令和 `check` 类验收标准以 `shell=True` 在你的机器上运行，限制只有 1800 秒超时和剥过凭据的环境。
- **门禁通过不等于改对了。** 门禁证明的是：配置的命令退出 0、diff 没越出租约、风险档位已处理、提交带 `Task-Id`。`judge` 类标准只检查"声明过证据"，永远不验证。
- **签名很弱。** 审批令牌用的是同用户可读的 HMAC 对称密钥；intent 的"签字"就是在 front-matter 里写 `signed: true`。
- **单机、单仓库、以 Windows 为主。** 只有一个 SQLite 文件；并发只测到 8 个进程，不是 50；编队脚本只有 PowerShell 版本。
- **没有合并队列，不自动合并。** 循环停在 `review`。第一个并行分支合并后，其余分支要人工 rebase。
- **很多设计里的指标没有采集。** 回滚率、缺陷逃逸率、评审反对率、人签延迟都还没有事件来源；预算按抽象"单位"计，不是 token 或钱。

### 它保证什么

每条都有测试；完整的 14 条不变量见 [docs/03 §5](docs/03-data-model-and-protocol.md)。

- 同一路径同一时刻至多一个写租约（8 个进程抢同一路径，恰好 1 个成功）。
- 准入拒绝（WIP、预算、每持有者上限、冷却）是原子的：WIP 上限为 2 时 8 个并发 claim，恰好 2 个成功。
- 越出任务租约路径的 diff 被拒绝，从分叉点算起。
- T2 改动（不可逆，或改门禁配置、关键路径）没有绑定该 diff 的一次性令牌就失败。
- 失败回合不会污染下一轮；尝试预算耗尽进入 `escalated`，不会无限重试。
- 断线 agent 的任务在宽限期内为它保留，过期后可被他人领取。

### 快速开始

环境：Python 3.11+、git，零第三方依赖。用 `PYTHONPATH` 从源码运行，或 `pip install -e .` 得到 `orchestra` 命令。

```powershell
$env:PYTHONPATH = "<agent-orchestra 路径>\src"
cd <你的项目>
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"     # 先提交，否则第一个门把它算成越界

# 合并之前必须有已签字的 intent：
#   ledger/intents/I-0001.md  ->  ---  signed: true  author: 你  ---

python -m orchestra.cli --repo . task new --title "修复配置加载的空指针" `
  --paths src/core --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_config|空配置用例通过"

# 用你的 agent 跑一轮（用绝对路径：worktree 里检出的是 main 上的文件）
python -m orchestra.cli --repo . loop --once `
  --agent-cmd "python <agent-orchestra 路径>\scripts\agent_run.py {brief} -m <模型 id>"

# 看过 diff 后，在任务 worktree 里跑 merge 门
python -m orchestra.cli --repo . gate run --task T-0001 --stage merge --worktree .orchestra/worktrees/T-0001
python -m orchestra.cli --repo . stop                 # kill switch：下一轮开始前退出
```

并行跑多个 agent：[docs/14-local-fleet.md](docs/14-local-fleet.md)。按路线图队列自主轮次：[docs/11-rounds.md](docs/11-rounds.md)。外部贡献者通过签名 git ref 加入：[docs/12-join.md](docs/12-join.md)。

### 退出码即契约

| 退出码 | 含义 |
| --- | --- |
| `0` | 通过 |
| `1` | 拒绝 |
| `2` | 用法错误 |
| `3` | 租约冲突 |
| `4` | 需要人签 |
| `5` | 准入拒绝，带机器可读的 `reason` |
| `6` | 基础设施故障：不判负，不计尝试预算 |

### 目录

```text
src/orchestra/     控制面本体（只用标准库）：cli、ledger、leases、store、policy、gates、runner、loop……
tools/, scripts/   参考适配器、agent_run.py、local-fleet.ps1、verify.ps1
tests/             unittest，用真实的临时 git 仓库
bench/             基准评测集：19 个带隐藏测试的任务与 configs.json（docs/16-bench.md）
bench/multidev/    `bench multidev` 的多开发者场景：issue 与 split 的对比（docs/17 §9）
docs/              局限、设计、实现记录、操作手册（地图：docs/README.md）
adr/               已冻结的决策
config/            本仓库自己的配置：它用自己管理自己
ledger/, roadmap/  本仓库自己的任务、intent 与路线图队列
```

### 测试

```powershell
powershell -File .\scripts\verify.ps1
# 或
$env:PYTHONPATH = "$PWD\src"; python -m unittest discover -s tests -t .
```

169 个用例，在 Linux（Python 3.13）上通过；v0.7.0 的 156 个也在 Windows 上通过。9 个签名用例需要 `ssh-keygen`，没有时跳过。

### 文档

先读 [docs/00-limitations.md](docs/00-limitations.md)，再看 [docs/README.md](docs/README.md) 的地图。改架构之前先量：`orchestra bench`（[docs/16-bench.md](docs/16-bench.md)）。版本历史在 [CHANGELOG.md](CHANGELOG.md)，计划在 [ROADMAP.md](ROADMAP.md)，贡献规则在 [CONTRIBUTING.md](CONTRIBUTING.md)。

`release/agent-orchestra-0.5.1/` 早于 v0.7.0 的安全修复，不要再分发。

状态：开发中，v0.7.0。许可证：MIT，见 [LICENSE](LICENSE)。
