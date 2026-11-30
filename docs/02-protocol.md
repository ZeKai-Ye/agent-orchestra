# 02 · 单机层：数据模型与协议

[01](01-architecture.md) 里"单机层"的展开：存什么、状态怎么走、租约和准入怎么做、断线后任务归谁。跨开发者的 board 在 [05](05-multi-developer.md)。

## 1. 存在哪里

| 介质 | 位置 | 进 git 吗 | 内容 |
| --- | --- | --- | --- |
| 任务账簿 | `ledger/tasks/<id>.json` | 是 | 一任务一文件，见 §2 |
| intent | `ledger/intents/<id>.md` | 是 | 人写的方向，见 §2.2 |
| 配置 | `config/orchestra.toml` | 是 | 门禁、风险规则、domain、准入参数；本身是 T2 |
| 瞬时状态 | `.orchestra/state.db`（SQLite，WAL） | 否 | 租约、事件、nonce、预算、冷却 |
| 工作区 | `.orchestra/worktrees/<task>`、`briefs/`、`gate-results/` | 否 | 每任务一个 worktree，分支 `agent/<lineage>/<task>` |

原则：**需要原子的放 SQLite，需要审阅的放 git。** 没进仓库的东西，跨机器就当它不存在。

## 2. 实体

### 2.1 任务 `ledger/tasks/<id>.json`

| 字段 | 说明 |
| --- | --- |
| `schema_version` | 当前 2；1 仍可读 |
| `id`、`title` | `T-0001`；一句话说清要改什么 |
| `role`、`domain`、`lineage` | 角色；所属 domain（= 所有权 = 租约域）；生产方血统，只用于路由和统计，不用于授权 |
| `intent` | 关联的 intent；`merged` 必需且已签字 |
| `state` | 见 §3 |
| `paths` | 授权写域，scope guard 的唯一依据 |
| `attempt` | `{used, max}`，超预算只能升级 |
| `risk` | `{class, signals, reasons, digest}`，由门禁机械写入 |
| `lease` | `{group, holder, mode, paths, ttl, expires_at}` |
| `acceptance`、`acceptance_digest` | 验收标准和它的冻结摘要，见 §6 |
| `dead` | 死路清单，见 §5 |
| `suspension` | 断联保留信息，见 §7 |
| `fingerprint` | `sha256(paths, failure_signature)`，同指纹只警告不阻塞 |
| `revision`、`history` | 每次落盘 +1；`{at, from, to, actor, note}` 只追加 |

写入：临时文件 + `os.replace`（原子），键排序（diff 友好）。所有写入都走 `TaskLedger.update()`，持有该任务的 OS 文件锁。

### 2.2 intent

```markdown
---
signed: true
author: kai
---
# 让配置加载不再抛空指针
可证伪预测：该异常在 24h 内归零。
```

`signed` 不是 `true` 时，`approved → merged` 被拒。这只是 front-matter，不是密码学签名（[00](00-limitations.md) S6）。

### 2.3 SQLite 表

| 表 | 内容 |
| --- | --- |
| `leases` | `group_id, task_id, path, mode, holder, expires_at, state`；一组租约共享 `group_id`，续期和释放在同一事务里 |
| `events` | `at, kind, task_id, actor, payload`；所有指标和报告都从这里算 |
| `approvals_used` | `nonce` 主键，令牌重放被主键冲突拦住 |
| `budget` | 按 scope（`intent:<id>`、`lineage:<name>`）记 `ceiling` 和 `spent` |
| `cooldowns` | `(holder, task_id) → until` |

## 3. 状态机

```text
proposed ──→ claimed ──→ in_progress ──→ review ──→ approved ──→ merged
    │            │            │  ↑           │  │
    │            │            │  └───────────┘  │        （打回：attempt++）
    │            ├──────────→ proposed          │
    ├──────────→ abandoned                      └──→ abandoned
    └──（仅治理层）──→ quarantined
claimed / in_progress / blocked ──（租约过期，reap）──→ suspended
suspended ──（原持有者在宽限期内 resume）──→ claimed
suspended ──（宽限期过）──→ proposed        suspended ──（尝试耗尽）──→ abandoned
任何非终态 ──→ escalated（超预算 / 需要人决定）     escalated ──→ proposed（治理重置）
merged / abandoned 是终态
```

- 边是白名单，非法迁移直接非零退出。
- `review → in_progress` 自动 `attempt.used += 1`，超过 `max` 就拒绝并要求 escalate。
- `quarantined` 只有 `--actor governance:*` 能进。

## 4. 租约与准入

```text
acquire(task, holder, paths, mode, ttl):
  if mode == repo: 需要 kind=repo_lease 的人签令牌
  scopes = 规范化后按字典序排序              # 固定加锁顺序，所以不会死锁
  BEGIN IMMEDIATE                            # 抢写锁，等价于 CAS
     与未过期租约前缀重叠（read 与 read 不冲突）→ ROLLBACK，退出码 3
     每个 scope 插一行，共享 group_id，写事件 lease.acquired
  COMMIT
```

- **模式**：`read`（共享）/ `write`（文件或目录）/ `module`（整模块独占）/ `repo`（全仓独占，需人签）。
- **重叠**：`src` 与 `src/core/app.py` 冲突，`src/a` 与 `src/ab` 不冲突。
- **续期**：超过 `max_ttl` 拒绝；**已过期的组不能续期**，否则会出现两个有效写租约。loop 在 agent 和门禁运行期间用心跳线程续期（[04](04-loop.md)）。
- **回收**：`reap` 把过期租约标为 `expired`，任务进入 `suspended`（§7）。没有守护进程，要定时跑。

**准入**在同一个临界区里完成（`admission.lock` + 事务），命中任一条都返回退出码 5，并释放已拿到的租约，任务留在 `proposed`：

| reason | 规则 |
| --- | --- |
| `wip_limit` | `claimed + in_progress + review` 达到 `[scheduler] wip_limit` |
| `holder_limit` | 同一 holder 的并行任务数达到 `per_holder_limit` |
| `budget_exceeded` | `intent:<id>` 或 `lineage:<name>` 任一 scope 超出 `ceiling`；单位是任意数，不是钱 |
| `cooldown` | 同一 holder 以 `out_of_time` / `other` 交回过这个任务，冷却 `cooldown_minutes` |
| `suspended` | 任务正为断联的原持有者保留 |

## 5. 死路清单

`dead` 是有上限（20 条）的追加数组 `{at, reason, note, actor}`。来源有两个：手工 `task dead`，以及 `task return`（loop 交回时自动写）。`reason` 是枚举：`gate_failed` / `scope_violation` / `agent_failed` / `no_progress` / `missing_lemma` / `out_of_time` / `blocked_externally` / `submitted` / `reduced` / `other`。

它是**给下一个领取者的输入**：brief 里的 `dead_approaches` 就是它。

## 6. 验收标准

质量判据必须和任务一起冻结，否则执行方和评审方各按各的理解走。

```json
"acceptance": [
  {"id": "A1", "class": "check", "criterion": "python -m unittest tests.test_gate -k scope", "note": "scope gate rejects escapes"},
  {"id": "A2", "class": "judge", "criterion": "the error names file and line", "note": "reviewer reads the diff"}
]
```

| class | 谁判定 | 门禁做什么 |
| --- | --- | --- |
| `check` | 一条命令 | 在 worktree 里执行（`shell=True`，1800 秒上限），退出 0 才通过 |
| `judge` | 人 | 只检查 `notes/<task>.md` 里有没有以该 id 开头的证据行，标注 `declared, not verified`（C3） |

- **冻结**：`acceptance_digest` 在创建时算出，每次加载都重算；被改过，门禁的 `ledger` 步骤就失败。要改标准只能新建任务。
- **必填**：`task new` 不带 `--acceptance` 会被拒；`--no-acceptance` 是显式弃权，这样的任务过不了 merge 门。

## 7. 断联

断线是常态。任务不会立刻回到池子，也不会永远卡住：

```text
claimed / in_progress / blocked ──（租约 TTL 到期，reap）──→ suspended
suspended ──（同一 holder 在宽限期内 resume）──→ claimed      # 尝试计数不变
suspended ──（宽限期过，reap）──→ proposed                     # 任何人可领
suspended ──（尝试预算已耗尽）──→ abandoned
```

宽限期是 `resume_grace_minutes`（默认 120 分钟）。断线不消耗尝试次数：这是环境问题，不是 agent 判断错了（与退出码 6 同义）。

重连的 agent 先问 `task status --task T --holder H`，得到的结论是以下之一：`yours` / `suspended-for-you` / `reassignable` / `suspended-for-other` / `held-by:<别人>` / `terminal:<状态>`。还在宽限期内就 `task resume`。拒绝是分开的：别人持有是退出码 3；为别人保留中是退出码 5（`reason=suspended`）；宽限期已过再 resume 是退出码 1。

## 8. 交接

交接物 = 提交 + 门禁结果 + 账簿 history。对话不是交接物。人签令牌必须带 `prediction`（可证伪预测）和 `rollback`（回滚方案），为空则 `approval issue` 直接拒绝。
