# 10 · 循环开发：supervisor loop

本篇回答：`orchestra loop` 怎么保证"能一直干活又不会失控"，以及在本仓库上真跑一轮得到了什么。

## 1. 为什么是外层循环

agent 单次运行是无状态的。持续工作 = 外层驱动 + 状态外置（账簿、租约、事件）+ 停止条件。让 agent 在会话里自己"继续下一轮"会带来上下文膨胀、行为漂移、进程一死全丢、无法审计。

所以 `loop` 是一个普通进程，每轮都是一个可丢弃的完整回合：

```
reap → 选任务 → claim（准入）→ worktree + brief → reset → agent → gate
     → 通过：review ｜ 失败：return(原因)，耗尽则 escalate ｜ 每轮：指标快照
```

进程随时可以被 Ctrl-C 或 kill，下一轮从账簿和租约重建，最多丢一轮未提交的工作。

## 2. 每轮的硬约束（都有测试）

| 约束 | 实现 | 测试 |
| --- | --- | --- |
| 停止开关立即生效 | `.orchestra/STOP` 存在则本轮开始前退出 | `test_stop_file_prevents_any_round` |
| 失败必须留下原因 | `task return`：释放租约、写 `dead_approaches`、按原因进冷却 | `test_scope_violation_is_recorded_and_escalates` |
| 失败不污染下一轮 | 每轮开始与失败后 `reset --hard <当前 base>` + `clean -fd` | `test_failed_round_leaves_a_clean_worktree` |
| 准入拒绝就退避 | 退出码 `5` + `reason`，sleep 后重试，不消耗尝试预算 | `test_per_holder_limit_refuses_the_second_claim`、`test_cooldown_blocks_the_same_holder_only` |
| 基础设施故障不判负 | git 或 agent 无法启动 → 退出码 `6`，任务不动、尝试不涨 | `test_missing_agent_binary_is_a_fault_not_a_verdict`、`test_missing_worktree_is_a_fault` |
| 丢了租约就停手 | 心跳续约失败 → `lease.lost`，重置 worktree，不动账簿 | `tests/test_heartbeat.py` |

尝试预算耗尽 → `escalated`，循环不会再领取它（只有治理层能 `escalated → proposed`）。

## 3. 一次实测：loop 在本仓库上做一次真改动

任务 `ledger/tasks/T-0007.json`，配置 `config/orchestra.toml`（`impl` = `compileall`，`merge` = 全量测试）。agent 是确定性替身 `examples/loop_demo_agent.py`，不是模型。

| 步骤 | 结果 | 耗时 |
| --- | --- | --- |
| 第 1 轮（替身故意越界） | `scope` 失败 → `dead_approaches += scope_violation` → 回 `proposed` | 1.06s |
| 第 2 轮（替身读到 dead 后改对范围） | 门禁全绿 → `review` | 0.62s |
| `gate run --stage merge` | 全量测试通过，风险 T0 | 49.3s |
| `approved → merged` + `git merge --ff-only` | 合并进 main | — |

最有价值的一条：第 2 轮是因为读到了 brief 里的 `dead_approaches` 才改对了范围。"死路随任务下发"在实测里直接改变了一次行为。

这次实测暴露了两个只有真跑才会出现的 bug（失败回合污染下一轮、worktree 里是旧版 agent 脚本），以及一个按设计生效的拦截（预算封套到 10/10 后循环连续 `budget_exceeded` 退避）。修法见 [07](07-implementation-log.md) §3 第 8、9 条。

## 4. 用法

```powershell
# 一次（适合定时任务）
python -m orchestra.cli --repo . loop --once --agent-cmd "python my_agent.py --brief {brief}"

# 连续 10 轮，空转时等 30 秒
python -m orchestra.cli --repo . loop --max-rounds 10 --idle-sleep 30 `
  --agent-cmd "python my_agent.py --brief {brief}" --agent-env MY_FLAG=1

# kill switch
python -m orchestra.cli --repo . stop      # 下一轮开始前退出
python -m orchestra.cli --repo . resume
```

- `{brief}` / `{worktree}` / `{task}` 每轮替换。
- `--agent-env KEY=VALUE` 注入给 agent，不传给门禁；其余凭据类环境变量一律剥掉。
- `--timeout` 是单次 agent 调用的上限；`--heartbeat <秒>` 是续约间隔（默认 0 = 自动 `ttl/3`，夹在 [1, 60]）。
- agent 入口用绝对路径（worktree 里是 main 上的文件）。

## 5. 轮内续约

租约 TTL 与 agent 超时默认都是 1800 秒。不续约的话，一轮跑得比 TTL 长，worker 自己的租约会先过期，被别的 worker `reap` 后任务易主，而原 worker 还在往同一个 worktree 写。

所以 `loop` 在 agent 与门禁期间跑一个心跳线程：

- 续约成功 → 本轮继续，TTL 不再是轮次时长的上限。
- 续约失败（租约被 reap，或 holder 已不是自己）→ 写 `lease.lost`，重置 worktree，**不动账簿**（任务已经属于别人），本轮 `outcome=lease_lost`。
- 数据库忙（`sqlite3.Error`）不算丢租约，只记 `transient_errors`。

它不解决"死掉的 worker 还占着租约"，那是 TTL + `reap` 的职责。两个机制必须同时存在。

## 6. 判断这套循环是否值得继续用

- **值得**：多数任务的 `dead_approaches` 非空（循环在自我纠正），且 `review / rounds_done` 稳定在合理水平。
- **该停**：某任务反复 `scope_violation` 而 dead 不再增长（brief 没被读或 agent 不收敛），或 `budget_exceeded` 成为主要失败原因（封套配错）。

## 7. 边界

loop 不合并、没有优先级、单机、把 worker 当黑盒，见 [00](00-limitations.md) T2、T4、D1、A2。
