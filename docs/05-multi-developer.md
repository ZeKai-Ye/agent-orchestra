# 05 · 跨开发者层：board、issue 与 stack

[01](01-architecture.md) 里"跨开发者层"的展开：几个开发者各带一队 agent 时，怎么不冲突、怎么各自审批，以及为什么选了现在这套方案。

已定的前提（k，2026-11-29）：**只用 git 协调**；先做小规模（2–5 个开发者 × 每人 2–4 个 agent）；机制越简单越好；方案用 bench 选，判定规则事先定好；假设人的审核时间与改动量成正比。

## 1. 单机层在多人下缺什么

单机层的租约在各自的 SQLite 里，别的开发者看不见。按多开发者前提核对代码，缺口如下：

| # | 缺口 | 现在 |
| --- | --- | --- |
| G1 | 跨机器没有路径互斥 | **board 解决**：所有预留在同一个 ref 上整表 CAS |
| G2 | 任务号会撞（`_next_id` 扫本地文件取最大号） | **board 解决**：全局计数器（本地 `task new` 仍用本地号，D7） |
| G3 | 账簿不同步，每人看到的是自己机器上的状态 | 部分：board 上的任务状态是共享的，本地 `ledger/` 不是 |
| G4 | 审批没有可验证的人的身份（HMAC，每克隆一把密钥） | **board 解决**：SSH 签名，任何机器可验 |
| G5 | `[domains.*] owners` 配了但没人读 | **board 解决**：`check-merge` 按 owner 路由 |
| G6 | intent 的 `signed: true` 可伪造 | 未解决（S6） |
| G7 | rebase 改变 diff 摘要，审批随之失效 | **board 解决**：审批绑定 `git patch-id --stable` |
| G8 | 逻辑冲突不可见：改不相交的文件，对同一接口做出矛盾的修改；每个人只审自己那一半 | 未解决（C9）。模拟里三种方案的"合并后才坏"都还有 2 次 |

## 2. board 的数据与操作

`refs/orchestra/board` 指向一个只含 `board.json` 的提交：

```json
{"version": 1, "next_id": 14,
 "tasks":        {"T-0013": {"title": "...", "paths": [...], "domains": [...], "kind": "task|issue", "state": "open|claimed|done|dropped", "author": "..."}},
 "reservations": {"T-0013": {"holder": "...", "paths": [...], "kind": "task|issue", "since": 0, "expires_at": 0, "max_until": 0, "gated": "<patch-id>", "stacked_on": [...]}},
 "approvals":    {"T-0013": [{"signer": "...", "subject": "<patch-id>", "signature": "..."}]}}
```

每个操作都是一个纯函数（在 dict 上做检查和修改，不碰 git），由 `Board.transact` 套上 `fetch → 应用 → commit → push --force-with-lease` 的重试循环。所以策略可以不用 git 做单元测试，git 只有一处。

| 命令 | 作用 | 冲突时 |
| --- | --- | --- |
| `board new [--issue]` | 分配全局任务号；`--issue` 发布跨 domain issue | — |
| `board claim` | 预留任务的全部路径，一次 CAS 要么全拿到要么全失败 | 退出码 3，`reason=held_by:<任务>` 或 `blocked_by:<issue>` |
| `board beat` / `release [--done]` / `reap` | 续期、释放、回收过期预留 | 不是持有者时退出码 3 |
| `board gate --subject <patch-id>` / `--reopen` | 标记 issue 的改动已过门禁（别人可以叠加）/ 返工中 | — |
| `board approve` | 对 `(任务, patch-id)` 做 SSH 签名 | 签名验不过就拒绝 |
| `board check-merge` | 列出还缺谁的签名 | 缺签名时退出码 4 |
| `board show` | 打印整张表 | — |

## 3. 跨 domain 的工作：issue

只在单个 domain 里的任务直接 `claim`。跨 domain 的任务不能当普通任务认领，必须发成 issue：

1. **发布**：domain owner 或 agent 判断单个 domain 内做不完时，`board new --issue --paths <跨 domain 的路径>`。
2. **认领**：一次 CAS 写入一条阻塞预留。
3. **阻塞**：预留存在期间，与它路径重叠的新认领都被拒（`blocked_by:<issue>`）。
4. **完成**：合并后释放，被挡住的任务恢复可领。

为了不伤害异步（P1），有四条约束：

| 风险 | 约束 |
| --- | --- |
| 阻塞太粗，一个 issue 让别人整个 domain 停工 | **只阻塞 issue 声明的路径**，不阻塞整个 domain |
| 认领时路径上已有别人在做 | **排空而不是打断**：issue 先进入 `pending`，挡住新认领，等重叠的在途任务完成后自动变成 `active` |
| 认领后没人管 | issue 的 TTL 比普通任务短（2h 对 4h），并且有最长阻塞时长 `issue_max_block`（默认 24h），到期自动回收 |
| issue 太多 | 每个 domain 同时最多一个生效中的阻塞 issue |

**签字**：作者签自己的结果；diff 碰到的每个别人的 domain，都要有该 domain 的一位 owner 签名（`check-merge`）。他们的任务本来就被这个 issue 挡着，所以有动力尽快审。

## 4. stack：别干等签字

issue 的 agent 干完、门禁通过之后，改动已经被 patch-id 冻结，只是在等 owner 签字。`[coordination] stack = true` 时：

- issue 持有者执行 `board gate --subject <patch-id>`。
- 被它挡住的任务不再干等，而是叠在它的改动之上开工，预留里记下 `stacked_on`。
- 叠加的任务在 issue 合并之前不能合并：`check-merge` 返回 `stacked_on:<issue>`。
- issue 被退回返工时执行 `board gate --reopen`；已经叠上去的任务基线变了，要 rebase。

模拟里 owner 只审自己 domain 那部分 diff，作者审全部。这是审核方式的假设，代码没有强制。

## 5. 为什么是 issue + stack：两轮选型

两轮都用 `bench multidev`（[06](06-bench.md) §6）：8 个手写场景（2–3 个开发者，每人 2 个 agent，按 UTC 时段在线，跨三个时区），10 个种子。agent 是脚本化的，测试是真跑的，人是一个排队模型。

### 5.1 第一轮：issue 对 split（规则事先定好）

split 是对照方案：跨 domain 任务要么拆成"契约子任务 + 每个 domain 一个子任务"，要么由被波及 domain 的 owner 事先签一次性授权。

规则：主指标（跨 domain 隐藏测试通过率）分出胜负就选高的；在噪声内就选更简单的 issue，除非它的阻塞时长超过 split 的 2 倍。

| 指标 | issue | split |
| --- | --- | --- |
| 跨 domain 通过率（主指标） | 1.000 | 1.000 |
| 被阻塞的单元·小时 | **72** | 251 |
| 跨 domain 交付时长 | **17.2h** | 24.1h |
| 人工审核分钟 | 200 | **122** |
| 未经 owner 审核的改动行 | 0 | 8（授权路径） |

主指标饱和（脚本化 agent 的返工总能成功），所以由规则 2 选了 issue。split 还要求测试文件也按 domain 分开，否则拆不开。**split 之后从代码里移除了。**

### 5.2 第二轮：对 baseline（GitHub flow + CODEOWNERS + 合并队列）

baseline（`ghflow`）是现在多人团队用 agent 的实际做法：不认领、不预留，每个 agent 直接开 PR；作者审，再加每个被碰到 domain 的一位 owner 审整个 PR；合并队列在最新主干上重跑测试，冲突或变红就退回，旧审批作废。

为了分出正确性，加了一个假设参数 `RESOLVE_ERROR = 0.3`：每次因为别人的改动而返工，有 30% 的概率解错冲突（保留自己基于旧主干的版本）。

判定规则（第一次跑之前写进代码 `versus_baseline`）：比通过率、交付时长、审核分钟三项，没有一项变差超出噪声，且至少一项变好超出噪声，才算超过。参评资格：每一行进入某个 domain 的改动都要经过该 domain owner 审核。

| 指标 | ghflow（baseline） | issue | **stack** |
| --- | --- | --- | --- |
| 全部条目通过率 | 0.879 ± 0.041 | 0.931 | **0.931** |
| 全部条目交付时长 | 9.1h ± 0.4 | 10.9h（更差） | 9.5h（噪声内） |
| 人工审核分钟 | 274 ± 16 | 200 | **136** |
| 白费的审核分钟（审完又冲突） | 83 | 7 | 7 |
| 合并后才坏 | 3.4 | 2.0 | 2.0 |

**issue 没有超过 baseline（交付更慢），stack 超过了。** 结果记录在 `ledger/bench/multidev-20261129T232030Z.{json,md}`。

### 5.3 敏感性：什么会让结论翻

| 改动 | stack 对 ghflow |
| --- | --- |
| `RESOLVE_ERROR` 取 0 或 0.5 | 仍然超过（取 0 时只靠审核分钟） |
| 所有人同一时段在线 / 每人 1 个 agent / 审核慢 4 倍 | 仍然超过 |
| 不做部分审核（只有叠加） | 仍然超过，审核分钟 274 → 200 |
| `issue_max_block = 8h` | **输**：跨时区的审批往返超过 8 小时，预留在签字到达前过期，重做又重审 |

所以 **issue 和 stack 的前提是 `issue_max_block` 大于最长的审批往返**。三个时区时约 24 小时，默认值刚好够。

### 5.4 这个结论能推多远

- **能说明**：在 2–3 人、跨时区、"审核时间 ∝ 行数"的假设下，stack 在认领时就避开冲突，又把等签字的时间拿来干后面的活，所以审核分钟少一半、正确率更高、交付持平。
- **不能说明**：真实 agent 的返工失败率（0.3 是假设）；真人是否接受"owner 只审自己那部分"，会不会漏掉跨 domain 的问题；"签了但没看懂"完全不在模型里（[00](00-limitations.md) E7–E9）。
- **可能推翻它的**：真实 agent 下 stack 的通过率明显更低；或者真人实验里多 owner 签字的负担远大于模型。

## 6. 还没做的

1. **接线**（D7）：loop/runner 先拿 board 预留再拿本地租约；`orchestra merge` 调用 `check-merge`；本地 `task new` 改用 board 的任务号。
2. **真实 agent 跑 `bench multidev`**，用测出来的返工失败率代替 0.3。
3. **真人实验**：2–3 个人各负责一个 domain，在真实小项目上跑一周，记录每次审批分钟、审批延迟、冲突返工次数，以及有没有"批了但没看懂对方接口的变化"。这是唯一能测 P4 的办法。
4. **接口所有权**（G8/C9）：`[interfaces.<名>] paths / owner / consumers`，碰到接口的 diff 至少 T1，merge 门额外跑登记的消费方测试。先做文件级，用 bench 量误报率。
5. 合并队列的投机验证：把排队的分支叠在一起跑 merge 门，抓"各自都过、合在一起坏"。
