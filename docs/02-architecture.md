# 02 · 工程架构

## 1. 三个面

```text
                  ┌──────────── Orchestrator（按需调用的 Python CLI）──────────┐
  人签令牌 ─────→ │ 账簿 │ 准入（WIP/预算/冷却）│ 租约 │ 风险分档 │ 事件 │ 快照 │
                  └───────▲───────────────────────────────────▲──────────────┘
             brief.json   │                                   │ gate-result.json
                  ┌───────┴────────┐                 ┌────────┴─────────┐
                  │ Agent Runner   │                 │ Gate Runner       │
                  │ 现成 CLI agent │                 │ 本地与合并前用同  │
                  │ + git worktree │                 │ 一份代码          │
                  └───────┬────────┘                 └────────┬─────────┘
                          └──────────→ git（证据面）←──────────┘
             ledger/tasks/*.json · ledger/intents · adr · config/orchestra.toml · refs/claims/*
```

- **控制面**：SQLite（WAL），存租约、事件、一次性 nonce、预算、冷却、critic 统计。所有子命令只是它的门面。租约不写进 git（ADR 0001）。
- **执行面**：一任务一 worktree（`.orchestra/worktrees/<task>`），分支 `agent/<lineage>/<task-id>`。`brief.json` 写死租约路径、门禁命令、验收标准和死路清单。**agent 不能自己宣告成功，只有门禁能。**
- **证据面**：一任务一 JSON 的账簿、intent、ADR、配置，外部加入模式下还有 `refs/claims/*`。没进仓库的视为不存在。

## 2. 组件（与代码一一对应）

| 组件 | 文件 | 职责 | 不做什么 |
| --- | --- | --- | --- |
| 门面 | `cli.py` | 子命令、退出码、全局 `--repo/--json` | 不藏业务规则 |
| 账簿 | `ledger.py` | 一任务一 JSON 原子写、状态机白名单、intent 读取、指纹、死路 | 不做调度决策 |
| 租约 | `leases.py` | 有序加锁、TTL、续期、回收、审计快照 | 不判断任务该不该做 |
| 存储 | `store.py` | SQLite schema、事务、事件、nonce、预算、冷却 | 不存任务正文 |
| 政策 | `policy.py` | 配置读取、diff → 风险档位、审批令牌签发与校验 | 不执行命令 |
| 门禁 | `gates.py` | 机械门顺序执行、scope guard、验收标准、债务、溯源；所有 git 访问 | 不修改代码 |
| 凭据剥除 | `envscrub.py` | 给 agent 与门禁子进程剥凭据类环境变量 | 不是沙箱（见 [00](00-limitations.md) S2–S4） |
| 文件锁 | `fslock.py` | OS 咨询锁（任务文件、id 分配、准入临界区） | 不跨主机 |
| 轮次原语 | `runner.py` | 准入 + 租约 + 预算的 claim、worktree/brief、跑 agent、return/escalate、心跳 | 不决定下一轮做什么 |
| 循环 | `loop.py` | `reap → 选任务 → claim → reset → agent → gate → review/return`、kill switch、退避 | 不合并（停在 review） |
| 自主轮次 | `roadmap.py` / `research.py` / `critic.py` | 路线图队列、三查与提拔、critic 配对与轮换 | 不改 `ROADMAP.md` 叙事 |
| 验收标准 | `acceptance.py` | 解析 `check`/`judge`、摘要、渲染 | 不判断 `judge` 是否成立 |
| 外部加入 | `coord_git.py` / `handles.py` | git ref claim、SSH 签名 handle | 不做服务器端保护 |
| 报告 | `report.py` | 把事件和账簿聚成会话报告 | 不做导出/聚合服务 |
| 路径 / 时钟 | `paths.py` / `clock.py` | 唯一一套路径代数；可注入时间 | — |
| 参考适配器 | `tools/agent_adapter.py`、`scripts/agent_run.py` | 读 brief、跑 agent、取门禁结论 | 不属于包，不 import `orchestra.*` |

"唯一一套路径代数"是刻意的：`is_within` / `overlaps` / `glob_match` 同时服务租约冲突、scope guard 和风险规则，避免三处边界不一致。

依赖方向单向：`cli → runner/loop/gates/ledger/leases/policy → store/paths/clock`。

## 3. 与 CLI agent 的集成契约

runner 只承诺三件事：

1. **输入**：`.orchestra/briefs/<task>.json`（任务、`lease_paths`、门禁命令、验收标准、`dead_approaches`、必需 trailer）。用什么模型、什么工具，控制面不关心。
2. **输出**：worktree 里的提交 + 一次 `gate run` 的结论。没有 diff 就没有交付，对话记录不算。
3. **失败信号**：退出码（下表）。agent 据此换策略或升级，不许原地重试，尝试预算会拦住。

| 退出码 | 含义 |
| --- | --- |
| `0` | 通过 |
| `1` | 拒绝 |
| `2` | 用法错误 |
| `3` | 租约冲突 |
| `4` | 需要人签（T2 缺有效令牌） |
| `5` | 准入拒绝（WIP / 预算 / 每持有者上限 / 冷却 / 悬挂），带机器可读 `reason`（ADR 0005） |
| `6` | 基础设施故障，不判负，不计尝试预算（ADR 0007） |

接入一个 agent 就是写一个 subprocess 适配器。控制面不引入任何模型 SDK。

## 4. 技术选型

| 选择 | 理由 |
| --- | --- |
| Python 3.11+，只用标准库 | 目标机器已有 Python 与 git，任何容器都能直接跑（ADR 0002） |
| SQLite（WAL） | 单机够用；`BEGIN IMMEDIATE` 就是 CAS；少一个要运维的进程 |
| 任务用 JSON，配置用 TOML | 机器写的状态要保证往返语义；`tomllib` 是标准库 |
| 瞬时状态在 SQLite，长期证据在 git | 一个要原子，一个要可 review |
| PowerShell 脚本薄封装 | 主要工作环境是 Windows；脚本只设 `PYTHONPATH` 和串命令 |

## 5. 运行形态

- **单机**：按需调用 CLI，N 个 agent 共享 `$repo/.orchestra/state.db`。写事务串行化。
- **多机**：需要换 Postgres，替换点是 `LeaseManager` 与 `Store` 的少数方法。未实现。
- **崩溃恢复**：租约带 TTL，`lease reap` 把死 agent 的路径放回池子，任务进入 `suspended` 等原持有者，宽限期后回到 `proposed`。没有守护进程，需要定时跑 `reap`。

## 6. 明确不做

不改模型、不写工具循环、不做向量记忆、不做自由对话协调、不做沙箱。这些是 agent 或运行时的事；控制面只提供可验证的协作骨架。

做不到的部分见 [00-limitations.md](00-limitations.md)。
