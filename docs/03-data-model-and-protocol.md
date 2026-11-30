# 03 · 数据模型与协作协议

## 1. 实体

### 1.1 任务账簿 `ledger/tasks/<id>.json`（进仓库，一任务一文件）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | int | 当前 2；1 仍可读 |
| `id` | str | `T-0001` 形式 |
| `title` | str | 一句话说清要改什么 |
| `role` | enum | `patch` / `refactor` / `test` / `verify` / `research` / `critic` / `coordinate` |
| `domain` | str | 与 `[domains.*]` 对齐（域 = 所有权 = 租约域） |
| `lineage` | str | 生产方血统（模型 + 提示版本），只用于路由与统计，不用于授权 |
| `intent` | str \| null | 关联 `ledger/intents/<id>.md`；`merged` 必需且已签字 |
| `state` | enum | 见 §2 |
| `paths` | str[] | 授权写域，scope guard 的唯一依据 |
| `deps` | str[] | 任务依赖 |
| `fingerprint` | str | `sha256(canonical{paths, failure_signature})`，**建议性**去重 |
| `attempt` | obj | `{used, max}`，超预算只能升级 |
| `risk` | obj | `{class, signals, reasons, digest}`，由门禁机械写入 |
| `lease` | obj \| null | `{group, holder, mode, paths, ttl, expires_at}` |
| `acceptance` / `acceptance_digest` | obj[] / str | 验收标准与其冻结摘要，见 §6 |
| `dead` | obj[] | 死路清单，见 §3.7 |
| `suspension` | obj \| null | 断联保留信息，见 [13](13-disconnect.md) |
| `revision` | int | 每次落盘 +1 |
| `history` | obj[] | `{at, from, to, actor, note}`，只追加 |

写入方式：临时文件 + `os.replace`（原子），键排序（可 diff、冲突面小）。所有写入走 `TaskLedger.update()`，持有任务文件锁（§3.6）。

### 1.2 intent `ledger/intents/<id>.md`（人写的方向）

```markdown
---
signed: true
author: kai
expires: 2026-12-31
---
# 让配置加载不再抛空指针
可证伪预测：该异常在 24h 内归零。
```

`signed` 不是 `true` 时，`approved → merged` 被状态机拒绝。注意这只是 front-matter，不是密码学签名（[00](00-limitations.md) S6）。

### 1.3 SQLite 表（`.orchestra/state.db`）

| 表 | 内容 |
| --- | --- |
| `leases` | `group_id, task_id, path, mode, holder, lineage, created_at, expires_at, state`；一组租约共享 `group_id`，续期/释放在同一事务 |
| `events` | `at, kind, task_id, group_id, actor, payload`；指标与报告全部从这里算 |
| `approvals_used` | `nonce PRIMARY KEY`；令牌重放由主键冲突拦住 |
| `budget` | 按 scope（`intent:<id>`、`lineage:<name>`）记 `ceiling` 与 `spent` |
| `cooldowns` | `(holder, task_id) → until` |
| `critic_stats` | `holder, confirm_streak, last_verdict, last_at` |

## 2. 状态机

```text
proposed ──→ claimed ──→ in_progress ──→ review ──→ approved ──→ merged
    │            │            │  ↑           │  │
    │            │            │  └───────────┘  │        (打回：attempt++)
    │            ├──────────→ proposed          │
    ├──────────→ abandoned                      └──→ abandoned
    └──(governance only)──→ quarantined
claimed / in_progress / blocked ──(租约过期，reap)──→ suspended
suspended ──(原 holder 在宽限期内 resume)──→ claimed
suspended ──(宽限期过)──→ proposed      suspended ──(尝试耗尽)──→ abandoned
任何非终态 ──→ escalated（超预算 / 需人决）      escalated ──→ proposed（治理重置）
merged / abandoned 为终态
```

- 边是白名单，非法迁移直接非零退出。
- `quarantined` 只有 `--actor governance:*` 能进。
- `review → in_progress` 自动 `attempt.used += 1`；超过 `max` 直接拒绝并要求 escalate。
- 被 critic `refuted` 的任务不能进入 `merged`（[11](11-rounds.md) §9）。

## 3. 租约

```text
acquire(task, holder, paths, mode, ttl, token?):
  if mode == repo: 需要 kind=repo_lease 的人签令牌
  scopes = normalize_all(paths) 按字典序排序         # 固定加锁顺序 → 无死锁
  BEGIN IMMEDIATE                                    # 抢写锁，等价 CAS
     conflicts = 未过期租约中与前缀重叠者（read 与 read 不冲突）
     if conflicts: ROLLBACK; 抛 LeaseConflict（退出码 3）
     INSERT 每个 scope 一行，共享 group_id；写事件 lease.acquired
  COMMIT
```

- **模式**：`read`（共享）/ `write`（文件或目录）/ `module`（整模块独占）/ `repo`（全仓独占，需人签）。
- **重叠判定**：`src` 与 `src/core/app.py` 冲突，`src/a` 与 `src/ab` 不冲突。
- **续期**：`expires_at = now + ttl`，超过 `max_ttl` 拒绝；**已过期的组不能续期**（否则会出现两个有效写租约）。loop 在 agent 与门禁运行期间用心跳线程续期（[10](10-loop.md) §5）。
- **回收**：`reap` 把过期的活跃租约标为 `expired`，任务进入 `suspended`（[13](13-disconnect.md)）。
- **审计**：`lease snapshot` 把活跃租约导出成 `ledger/leases.snapshot.jsonl`。

### 3.5 预算封套（准入控制）

claim 时在**一个事务内**同时扣 `intent:<id>` 与 `lineage:<name>` 两个 scope，任一超限则整体拒绝（退出码 `5`，`reason=budget_exceeded`），已拿到的租约释放，任务留在 `proposed`。没有登记 `ceiling` 的 scope 只记花费不拦截。单位是任意数，不是钱。

### 3.6 文件锁

每次迁移都是 read-modify-write。`TaskLedger.update(task_id, mutator)` 持有 `.orchestra/locks/task-<id>.lock` 上的 OS 咨询锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`）；id 分配持 `ledger.lock`；WIP 检查与租约获取在 `admission.lock` 临界区里完成，避免"先查后做"放进超额任务。锁只在本机有效（ADR 0004）。

### 3.7 死路清单（`dead`）

有上限（20 条）的追加数组 `{at, reason, note, actor}`。写入途径：`task dead`（手工）与 `task return`（循环交回时自动）。`reason` 是枚举：`gate_failed` / `scope_violation` / `agent_failed` / `no_progress` / `missing_lemma` / `out_of_time` / `blocked_externally` / `submitted` / `reduced` / `other`。

它是**给下一个领取者的输入**：`worktree create` 与循环会把它写进 brief 的 `dead_approaches`。

### 3.8 冷却与每持有者上限

以 `out_of_time` / `other` 交回任务时写入 `cooldowns`，时长由 `[scheduler] cooldown_minutes` 决定，只影响同一 holder。`[scheduler] per_holder_limit` 限制一个 holder 同时持有的任务数。命中时退出码 `5`，`reason=cooldown` 或 `holder_limit`。

## 4. 指纹去重（建议性）

`claim` 时若已有同指纹的活跃任务，只警告并记入 history，不阻塞领取。硬阻塞会让同一故障无人认领，也会误杀"两个 agent 竞争同一修复"的有价值场景。只有结构化键，没有语义相似度。

## 5. 不变量（测试逐条断言）

1. 同一路径同一时刻至多一个写租约（`read` 可共享）。
2. 状态迁移只走白名单边。
3. `merged` 必须绑定已签字 intent。
4. T2 无有效令牌则门禁失败（退出码 4）；令牌一次性、绑定 diff 摘要、带过期。
5. `git diff` 路径必须 ⊆ 租约路径（scope guard）。
6. 尝试次数超预算 → `escalated`，不许无限重试。
7. 过期租约可被回收，任务不会被死 agent 永久占住。
8. 准入拒绝有独立退出码 `5`，不留租约、不改任务状态。
9. 一任务一文件，并发写入经 OS 锁串行化，不丢更新。
10. 断联任务先为原持有者保留（`suspended` + 宽限期），过期才可被他人领取；尝试耗尽则废弃。
11. 已过期的租约不能被续期复活。
12. scope 与风险只看任务分叉点之后的改动（`merge-base`）。
13. merge 门判过的提交就是被合并的提交（固定 sha → 门禁 → `--ff-only <sha>`）。
14. 门禁配置、`handles/**` 与 `[paths] critical` 里的文件一律 T2。

## 6. 验收标准

质量的判定标准必须和任务一起冻结，否则执行方和评审方各按自己的理解走。

```json
"acceptance": [
  {"id": "A1", "class": "check", "criterion": "python -m unittest tests.test_gate -k scope", "note": "scope gate rejects escapes"},
  {"id": "A2", "class": "judge", "criterion": "the error names file and line", "note": "reviewer reads the diff"}
],
"acceptance_digest": "sha256:9f1abbd2..."
```

| class | 谁判定 | 门禁做什么 |
| --- | --- | --- |
| `check` | 一条命令 | 在 worktree 里执行（`shell=True`，1800 秒上限），退出 0 才通过 |
| `judge` | 人或 critic | 只检查 `notes/<task>.md` 里有没有以该 id 开头的证据行，通过时标注 `declared, not verified` |

- **冻结**：`acceptance_digest` 在创建时算出，每次加载任务都重算；被改过则门禁的 `ledger` 步骤失败。改标准的唯一途径是新建任务。
- **必填**：`task new` 不带 `--acceptance` 会被拒，`--no-acceptance` 是显式弃权；没有标准的任务 `impl` 阶段可过，`merge` 阶段失败。
- **投影**：brief 带 `acceptance`；agent 的 prompt 逐条列出并要求把证据写进 `notes/<task>.md`（该文件被 scope 步骤豁免）。
- **路线图**：`roadmap promote` 把条目的 `accept` 转成 `A1|check|<命令>|<标题>`；没有 `accept` 的条目不能提拔。

`judge` 永远无法被机器验证，评审也还是一条 verdict 判整单，见 [00](00-limitations.md) C3、C4。

## 7. 交接

- 交接物 = 提交 + 门禁结果 + 账簿 history。对话不是交接物。
- 人签令牌必须带 `prediction`（可证伪预测）与 `rollback`（回滚方案），为空则 `approval issue` 直接拒绝。
