# 04 · supervisor 循环

`orchestra loop` 让一个开发者的 agent 持续干活又不失控。它是 [01](01-architecture.md) 单机层的驱动者。

## 1. 为什么是外层循环

agent 单次运行是无状态的。持续工作 = 外层驱动 + 状态外置（账簿、租约、事件）+ 停止条件。让 agent 在一次会话里自己"继续下一轮"，会带来上下文膨胀、行为漂移，进程一死全丢，也无法审计。

所以每一轮都是一个可以丢弃的完整回合：

```text
reap → 选任务 → claim（准入）→ worktree + brief → reset → agent → impl 门
     → 通过：review ｜ 失败：带原因交回，尝试耗尽则 escalate ｜ 每轮：指标快照
```

进程随时可以被 Ctrl-C 或 kill，下一轮从账簿和租约重建，最多丢一轮未提交的工作。

## 2. 每轮的硬约束

| 约束 | 实现 | 测试 |
| --- | --- | --- |
| 停止开关立即生效 | `.orchestra/STOP` 存在就在本轮开始前退出 | `test_stop_file_prevents_any_round` |
| 失败必须留下原因 | `task return`：释放租约、写死路、按原因进冷却 | `test_scope_violation_is_recorded_and_escalates` |
| 失败不污染下一轮 | 每轮开始和失败后 `reset --hard <当前 base>` + `clean -fd` | `test_failed_round_leaves_a_clean_worktree` |
| 准入拒绝就退避 | 退出码 5，sleep 后重试，不消耗尝试预算 | `test_per_holder_limit_refuses_the_second_claim` |
| 基础设施故障不判负 | git 或 agent 起不来 → 退出码 6，任务不动、尝试不涨 | `test_missing_agent_binary_is_a_fault_not_a_verdict` |
| 丢了租约就停手 | 心跳续期失败 → `lease.lost`，重置 worktree，不动账簿 | `tests/test_heartbeat.py` |

## 3. 轮内续期

租约 TTL 和 agent 超时默认都是 1800 秒。不续期的话，一轮跑得比 TTL 长，自己的租约会先过期，被别的 worker `reap` 后任务易主，而原 worker 还在往同一个 worktree 写。

所以 loop 在 agent 和门禁运行期间开一个心跳线程（独立的 SQLite 连接）：

- 续期成功：本轮继续，TTL 不再限制轮次时长。
- 续期失败（租约被 reap，或 holder 已不是自己）：写 `lease.lost`，重置 worktree，**不动账簿**（任务已经属于别人），本轮 `outcome=lease_lost`。
- 数据库忙（`sqlite3.Error`）不算丢租约，只记 `transient_errors`。

它不解决"死掉的 worker 还占着租约"，那是 TTL + `reap` 的事。两个机制必须同时存在。

## 4. token 计量

每轮 agent 启动前，runner 设置 `ORCHESTRA_USAGE_FILE`（路径在 worktree 外）。agent 或其适配器往里追加 JSON 行（`input_tokens`、`output_tokens`、`cost_usd`、`model` 等，都可选）。一轮结束后求和，写进 `agent.finished` 事件。**什么都没写就是"未计量"，绝不记为 0。** 已接上的适配见 [06](06-bench.md) §4。

## 5. 一次实测

在本仓库上，用确定性替身 `examples/loop_demo_agent.py` 跑任务 T-0007：

| 步骤 | 结果 |
| --- | --- |
| 第 1 轮（替身故意越界） | `scope` 失败 → 死路记 `scope_violation` → 回 `proposed` |
| 第 2 轮（替身读到死路后改对范围） | 门禁全绿 → `review` |
| merge 门 + `--ff-only` | 全量测试通过，T0，合并 |

第 2 轮是因为读到了 brief 里的 `dead_approaches` 才改对的。"死路随任务下发"在实测里直接改变了一次行为。

## 6. 什么时候该停

- **值得继续**：多数任务的 `dead_approaches` 非空（循环在自我纠正），`review / rounds` 稳定。
- **该停**：某任务反复 `scope_violation` 而死路不再增长（brief 没被读，或 agent 不收敛）；或者 `budget_exceeded` 成了主要失败原因（预算配错了）。

loop 不合并、没有优先级、把 agent 当黑盒，也还不读 board（[00](00-limitations.md) T2、T4、A2、D7）。用法见 [07](07-operations.md)。
