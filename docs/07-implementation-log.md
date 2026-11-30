# 07 · 实现记录：做了什么、试过什么、放弃了什么

这份文档记录**事实**：哪些能力真在跑、证据是哪个测试、哪些做法试过又改掉了。设计在 01–05，做不到的在 [00](00-limitations.md)，每个版本加了什么在 [CHANGELOG.md](../CHANGELOG.md)。

当前版本 v0.7.0（2026-11-29）。全量 204 个用例通过，9 个需要 `ssh-keygen` 的签名用例在没有它的环境里跳过。已在 Windows（Python 3.12）与 Linux（Python 3.13）上跑通。

## 1. 当前实现

| 能力 | 位置 | 关键证据 |
| --- | --- | --- |
| 任务账簿：一任务一 JSON、原子写、revision、schema v2 | `ledger.py` | `test_create_and_claim` |
| 状态机：11 态、白名单边、治理专属 `quarantined` | `ledger.py` | `test_illegal_transition`、`test_quarantine_is_governance_only` |
| intent 签字闸门 | `ledger.py` | `test_merge_requires_signed_intent` |
| 尝试预算 → escalate | `ledger.py`、`gates.py` | `test_attempt_budget` |
| 结构化指纹去重（建议性） | `ledger.py` | `test_fingerprint_dedup_is_structured` |
| 路径租约：四种模式、前缀重叠、TTL、续期、回收、快照 | `leases.py` | `test_same_path_is_exclusive`、`test_readers_share`、`test_ttl_expiry_and_reap` |
| 8 进程真并发抢同一路径：恰好 1 胜、7 个退出码 3 | `leases.py` + `store.immediate` | `test_eight_agents_race_for_one_path` |
| 已过期的租约不能被续期 | `leases.py` | `tests/test_review_fixes.py` |
| 准入：WIP、预算、每持有者上限、冷却、悬挂，退出码 5 + reason | `runner.py`、`store.py` | `test_budget_refusal_is_exit_5_and_releases_the_lease`、`test_wip_limit_refuses_with_reason` |
| WIP 准入临界区：8 并发、上限 2 → 恰好 2 个成功 | `runner.py` + `fslock.py` | `tests/test_review_fixes.py` |
| 任务文件 OS 锁，不丢更新 | `fslock.py` | `test_concurrent_attempts_do_not_lose_updates` |
| 崩溃回收：被 kill 的持有者在 TTL 后被回收 | `leases.reap` | `test_killed_holder_is_reaped_after_ttl` |
| 断联：`suspended` + 宽限期 + `task status/resume` | `ledger.py`、`runner.py` | `tests/test_disconnect.py` |
| 风险分档 T0/T1/T2、6 类信号、关键路径恒 T2 | `policy.py` | `RiskTests`、`tests/test_review_fixes.py` |
| 审批令牌：HMAC、绑定 diff、一次性、过期、必须带预测与回滚；密钥在仓库外 | `policy.py` | `ApprovalTests`、`tests/test_review_fixes.py` |
| 机械门 + scope guard（对 merge-base 求 diff） | `gates.py` | `GateTests`、`test_scope_guard_blocks_writes_outside_lease` |
| 验收标准：`check` 由门禁执行，`judge` 只查声明；摘要冻结 | `acceptance.py`、`gates.py` | `tests/test_acceptance.py` |
| 债务硬上限、`Task-Id` trailer | `gates.py` | `test_debt_budget_blocks_growth`、`test_merge_requires_task_id_trailer` |
| agent 与门禁子进程剥凭据 | `envscrub.py` | `AdapterTests`、`tests/test_review_fixes.py` |
| supervisor 循环、kill switch、死路下发、退出码 6 | `loop.py`、`runner.py` | `tests/test_loop.py` |
| 轮内心跳续约，丢租约即停手 | `runner.LeaseHeartbeat` | `tests/test_heartbeat.py` |
| 自主轮次：队列、三查、提拔、先红后绿 | `roadmap.py`、`research.py` | `tests/test_roadmap.py` |
| research / critic 交付物，反驳阻止合并；critic 自动配对与轮换 | `critic.py`、`gates.py` | `tests/test_research_critic.py`、`tests/test_critic.py` |
| git-native claim：ref CAS、SSH 签名、每个读路径验签 | `coord_git.py`、`handles.py` | `tests/test_join.py`（需要 `ssh-keygen`） |
| merge 门判过的 sha 就是被合并的 sha | `coord_git.py`、`cli.py` | `tests/test_review_fixes.py` |
| 指标快照与趋势、会话报告 | `cli.py`、`report.py` | `test_status_append_and_trend`、`tests/test_report.py` |
| token 计量：`ORCHESTRA_USAGE_FILE` 文件协议，`agent.finished` 带 usage，未上报记为未计量而不是 0 | `usage.py`、`runner.run_agent`、`loop.py`、`scripts/agent_run.py` | `tests/test_bench.py` `Metering` |
| 基准评测：19 个任务（隐藏测试 + 参考解）、single/loop/critic 配置、≥3 次重复、结果写 `ledger/bench/` | `bench.py`、`bench_probe.py`、`bench/` | `tests/test_bench.py`（含全任务集红→绿自检） |
| 多开发者协调 ref `refs/orchestra/board`：整表 CAS、全局任务号、跨任务路径互斥、issue / split+grant 两种跨 domain 模式、SSH 签名的授权与审批（绑定 `git patch-id`） | `board.py`、`cli.py board ...` | `tests/test_board.py`（线程竞争同一路径恰好 1 胜、并发建号不重复、两克隆看到同一状态；签名用例需要 `ssh-keygen`） |
| 多开发者模拟基准：8 个场景、none/ghflow/issue/stack/split、真实测试 + 脚本化 agent + 排队的人 + 返工出错率 | `multidev.py`、`bench/multidev/`、`cli.py bench multidev` | `tests/test_multidev.py`（场景自检、同种子同结果、git ref 与内存版一致、叠加的任务不会先于 issue 合并、ghflow 要 code owner 签） |
| stack：叠加在已过门禁的 issue 上，issue 合并前不得合并 | `board.mark_gated`、`claim`、`check_merge`；`cli.py board gate` | `tests/test_board.py` `test_st_*` |
| 参考适配器与本机编队脚本 | `tools/agent_adapter.py`、`scripts/agent_run.py`、`scripts/local-fleet.ps1` | `AdapterTests`；编队脚本只有手工实测（[14](14-local-fleet.md)） |

## 2. 保留的决策

| 决策 | 当时的备选 | 为什么选现在这个 |
| --- | --- | --- |
| 租约放 SQLite 事务 | 仓库内锁文件 | 文件锁并发即冲突、无 CAS（ADR 0001） |
| 机器写状态用 JSON | YAML | YAML 无往返语义保证，且需要第三方库 |
| 配置单个 TOML 文件 | 多个配置文件 | 配置漂移点只有一个 |
| 风险按 diff 机械计算 | agent 自报 | 自报必然乐观 |
| 令牌绑定 `sha256(路径集 + diff)` | 只绑 approval_id | 不绑内容等于签字后还能改 |
| 指纹只警告不阻塞 | 同指纹拒绝领取 | 硬阻塞会让故障无人认领 |
| 本地与合并前同一份门禁 | 本地轻、CI 重 | 两套判断必然漂移 |
| 续约修"活着被判死"，TTL 管"死了还占着" | 把 TTL 调大 | TTL 调大会把误判窗口一起调大 |
| 最小修法修双写租约：只让 `renew` 拒绝过期组 | `acquire` 顺手回收过期行 | 后者改变了 `reap` 的契约，`test_ttl_expiry_and_reap` 立刻失败 |

## 3. 试过、改掉的（不要再走）

1. **`--json` 只接受全局位置**：`task new --json` 报错。现在任何位置都接受。
2. **`init` 的产物不提交**：未跟踪的 `config/orchestra.toml` 被第一个门算作越界。必须先提交。
3. **`transition` 后再读 `task["lease"]` 去释放**：lease 已被置空，merged 后租约残留。改成先读再迁移。
4. **T2 被拒返回 `1`**：agent 分不清"改坏了"和"等签字"。统一返回 `4`。
5. **`diff_text` 包含 `ledger/` 与 `.orchestra/`**：门禁写账簿后摘要漂移，令牌永远对不上。用 pathspec 排除。
6. **风险规则用 `fnmatch`**：`src/*.py` 跨段匹配。改成段感知匹配。
7. **测试把改动提交到 `main`**：`git diff main` 为空。每个用例切 `agent/<lineage>/<id>` 分支。
8. **失败回合污染下一轮**：越界改动留在 worktree，下一轮 scope 永远失败，任务被误 escalate（T-0001 因此被废弃）。每轮开始与失败后都重置 worktree；v0.7.0 起重置到当前 base，连失败回合的**提交**也丢弃。
9. **worktree 里跑的是 main 上的旧版 agent 脚本**：改了脚本没提交，diff 为空。agent 入口必须用绝对路径。
10. **loop 整轮不续约**：agent 超时与租约 TTL 都是 1800 秒，一轮跑长了租约先过期，任务易主而原 worker 还在写。加心跳线程（独立 SQLite 连接，sqlite3 连接不能跨线程）。
11. **scope 对 main 尖端求 diff**：main 后来的提交被算作本任务越界（T-0012 的 8 个"越界"文件）。改为 `merge-base`。
12. **审批密钥在 `.orchestra/` 下**：agent 的 worktree 也在那里，`../../approval.key` 就能读到。移出仓库（ADR 0011）。
13. **WIP 先查后做**：8 并发、上限 2 时放进 4–7 个。加准入临界区。
14. **验收命令本来就绿**：R-0001..R-0003 用的是已经通过的测试套件，证明不了任何工作。promote 前先在 base 上跑一遍；`require_red = true` 时必须先红（模板默认 `false`，只警告）。
15. **`local-fleet.ps1` 把 `PYTHONPATH` 指向目标仓库的 `src`**：子进程 `ModuleNotFoundError`。改指向 orchestra 自己的 `src`。
16. **`report --all` 从 1970 年算起**：窗口改为从第一条事件算起。
17. **在 `if __name__ == "__main__"` 之后定义函数**：`NameError`。守卫必须在文件末尾。
18. **`fetch_claims` 不带 `--prune`**：origin 上已删除的 claim 在本地克隆里还在，本机拒绝自己重新认领。加 `--prune`。
19. **协调 ref 的提交内容相同就 sha 相同**：两个写入者算出同一张表时，第二次 `push --force-with-lease` 看起来"成功"了，并发建号拿到重复的任务号。提交信息里加随机 `writer-nonce`。
20. **拆分时一个测试文件覆盖两个 domain**：子任务路径必须不相交，拆不开。场景改成按 domain 分测试文件（真实仓库要用 split 也得这样）。
21. **拆分子任务的路径被别人占着时直接报冲突**：改为每个 tick 重试，并把等待计入阻塞时长。
22. **审核队列里 issue 优先**：想缩短 issue 等签字的时间，结果交付时长没有变化（瓶颈是在线时段，不是排队），去掉了。

## 4. 实测记录（dogfooding）

| 实验 | 结论 | 详见 |
| --- | --- | --- |
| T-0007：loop 在本仓库上做一次真改动 | 第 1 轮越界被拒，第 2 轮读到 `dead_approaches` 后改对范围，merge 门跑全量测试后合并 | [10](10-loop.md) §3 |
| T-0008 / T-0009：research 产出提案，critic 反驳空判据 | 空判据骗过了三查，没骗过 critic；反驳直接把条目改成 `dropped` | [11](11-rounds.md) §9 |
| T-0011 / T-0012：critic 自动配对 | 进入 review 的任务自动配了 critic | [11](11-rounds.md) §10 |
| `fleet-smoke`：opencode 端到端 | brief → prompt → agent（156 秒）→ 提交 → 门禁判定全链路真实发生 | [14](14-local-fleet.md) §10 |
| 会话报告 | 在本仓库生成成功，失败归因与账簿死路一致 | [15](15-session-report.md) |
| 跨 domain 协调选型：`bench multidev` 8 场景 × none/issue/split × 10 种子 | 主指标三者都是 1.000（脚本化 agent 分不出正确性）；issue 阻塞 72 vs 251 单元·小时、跨 domain 交付 17h vs 24h，审核分钟 200 vs 122。按事先的规则选 issue；`issue_max_block` 降到 8h 会翻成 split | [17](17-multi-developer-directions.md) §9 |
| 对 baseline（GitHub flow + CODEOWNERS + 合并队列） | issue 未超过（交付时长 +1.9h）；issue + 叠加 + 部分审核（stack）超过：通过率 0.931 对 0.879，审核分钟 136 对 274，交付时长持平。`issue_max_block = 8h` 时输 | [17](17-multi-developer-directions.md) §10 |

## 5. 复现

```powershell
powershell -File .\scripts\verify.ps1
$env:PYTHONPATH = "$PWD\src"
python -m unittest discover -s tests -t . -v
python -m unittest tests.test_core.LeaseTests.test_eight_agents_race_for_one_path -v
python -m unittest tests.test_join -v      # 需要 ssh-keygen；没有它会跳过 9 个用例
python -m orchestra.cli --repo . bench multidev run --seeds 10   # 跨 domain 选型实验，约 10 秒
```
