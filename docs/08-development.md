# 08 · 开发指南

写给下一个改这份代码的人（或 agent）。目标：**加能力有固定动作，改决策有留痕，试过的死路不再走一遍。**

## 1. 文档分工

| 内容 | 放哪里 | 什么时候改 |
| --- | --- | --- |
| 整体架构、组件、不变量、设计取舍 | [01](01-architecture.md) | 加组件、改层次、改契约时 |
| 某一层的细节 | [02](02-protocol.md)–[05](05-multi-developer.md) | 该层行为变了时 |
| 做不到什么 | [00](00-limitations.md) | 新增或解决一条局限时 |
| 每个版本改了什么 | [CHANGELOG.md](../CHANGELOG.md) | 每次发布；文档里不再写"哪一版加了什么" |
| 冻结的决定 | [adr/](../adr/) | 做了一个后续代码会依赖的选择时；改主意就新开一篇 |
| 计划 | [ROADMAP.md](../ROADMAP.md) | 里程碑状态变化时 |

规则：**行为变了但文档没动，就是没做完。** 文档冲突时以代码为准，并修正文档。

## 2. 常见改动

### 2.1 加一个门禁步骤

1. 在 `gates.run_gate` 里加 `step(name, ok, detail)`，位置遵守"便宜且确定的优先"。
2. 新增用例：一个通过、一个拒绝（断言 `step["ok"] is False` 且 `detail` 可读）。
3. 新的风险信号：在 `policy.detect_signals` 加信号，并在模板的 `[[risk.rule]]` 里登记。
4. 更新 [03](03-gates-and-trust.md) 的门序。

### 2.2 加一种租约模式

`leases.MODES` 加值；在 `acquire` 里定义它与其它模式的重叠规则；决定是否需要人签和默认 TTL。用例要覆盖两种模式互相冲突/共存的组合、TTL 过期、回收后自愈。更新 [02](02-protocol.md) §4。

### 2.3 改 board 的策略

策略都在 `board.py` 的纯函数里（`claim`、`check_merge` ……），先在 dict 上写单元测试，不要碰 `Board.transact`。改完跑 `bench multidev run --seeds 10`，把结果和 [05](05-multi-developer.md) §5 对比；判定规则要在跑之前写下来。

### 2.4 评估一个架构改进

先在 `bench/configs.json` 里给它开一个只改一个变量的配置（[06](06-bench.md) §3），跑出数据再决定要不要默认开。

### 2.5 接一个 agent 适配器

适配器不属于控制面，只走 CLI 契约（[01](01-architecture.md) §6），**不许 import `orchestra.*`**，否则内部重构会砸到所有适配器。不要在 agent 里自己重试整个任务，重试、退避、冷却都由 loop 管。

### 2.6 改 schema

`ledger.SCHEMA_VERSION` 加 1，`validate` 对旧版本给出可执行的错误信息，写迁移函数并在加载时惰性升级。任何 schema 变更都需要 ADR。

## 3. 测试规矩

- **一不变量一用例**，用例名直接写不变量（`test_same_path_is_exclusive`）。
- 时间走 `FakeClock` 或 `ORCHESTRA_NOW`，测试里不许 `sleep`。
- git 用真实的临时仓库，不 mock：`git diff` 的语义只能被真 git 固定住。
- 并发至少有一个真多进程用例：线程级并发证明不了 SQLite 的行为。
- 密钥写到临时目录，绝不落进仓库。
- 签名用例需要 `ssh-keygen`，没有时跳过；改 `board.py` 的签名部分时，必须在有 `ssh-keygen` 的机器上跑。
- 云端容器里跑测试需要 `GIT_CONFIG_GLOBAL=/dev/null`，并设置 `GIT_AUTHOR_*` / `GIT_COMMITTER_*`。
- 合并前跑 `scripts/verify.ps1`（或 `python -m unittest discover -s tests -t .`），全绿才合并。仓库没有 CI，这一步靠人。

## 4. 发布与 ADR

- 发布：`CHANGELOG.md` 加 `## [x.y.z] - YYYY-MM-DD`；`pyproject.toml` 与 `src/orchestra/__init__.py` 版本同步；打 tag `vX.Y.Z`；改账簿 schema 必须是大版本；发布说明写明"会让哪些旧账簿或旧令牌失效"。
- ADR：从 `adr/template.md` 复制为 `adr/NNNN-kebab-title.md`；只写背景、决定、被否决的选项、证伪条件；通过后不改正文，要改就新开一篇并互相引用。

## 5. 试过、改掉的（不要再走）

| # | 做法 | 出了什么问题 | 现在 |
| --- | --- | --- | --- |
| 1 | `init` 的产物不提交 | 未跟踪的 `config/orchestra.toml` 被第一个门算作越界 | 必须先提交 |
| 2 | 迁移后再读 `task["lease"]` 去释放 | lease 已被置空，merged 后租约残留 | 先读再迁移 |
| 3 | T2 被拒返回 `1` | agent 分不清"改坏了"和"等签字" | 统一返回 `4` |
| 4 | diff 摘要包含 `ledger/`、`.orchestra/` | 门禁写账簿后摘要漂移，令牌永远对不上 | 用 pathspec 排除 |
| 5 | 风险规则用 `fnmatch` | `src/*.py` 跨段匹配 | 段感知匹配 |
| 6 | 失败回合不重置 worktree | 越界改动留到下一轮，scope 永远失败，任务被误 escalate | 每轮开始和失败后重置到当前 base，连失败回合的提交也丢弃 |
| 7 | worktree 里用相对路径调用 agent 脚本 | 跑的是 main 上的旧脚本，diff 一直为空 | agent 入口用绝对路径 |
| 8 | 整轮不续租约 | agent 超时与 TTL 都是 1800 秒，长一轮租约先过期，任务易主而原 worker 还在写 | 心跳线程（独立 SQLite 连接） |
| 9 | scope 对 main 尖端求 diff | main 后来的提交被算作本任务越界 | 对 `merge-base` 求 diff |
| 10 | 审批密钥在 `.orchestra/` 下 | worktree 也在那里，`../../approval.key` 就能读到 | 移出仓库（ADR 0011） |
| 11 | WIP 先查后做 | 8 并发、上限 2 时放进 4–7 个 | 准入临界区 |
| 12 | 验收命令本来就绿 | 证明不了任何工作 | promote/建任务前先在 base 上跑；`require_red` |
| 13 | `local-fleet.ps1` 把 `PYTHONPATH` 指向目标仓库 | 子进程 `ModuleNotFoundError` | 指向 orchestra 自己的 `src` |
| 14 | 协调 ref 的提交内容相同就 sha 相同 | 两个写入者算出同一张表时，第二次 push 看起来"成功"，并发建号拿到重复的号 | 提交信息里加随机 `writer-nonce` |
| 15 | 每任务一个 claim ref 做跨机器互斥 | 两个不同 ref 的 push 都会成功，"查重叠再写入"不是原子的 | 整表放在一个 ref 上 CAS（board），claim ref 已移除 |
| 16 | 跨 domain 用"拆分 + 授权"（split） | 阻塞 3.5 倍、交付更慢、授权路径有未经 owner 审的改动，测试文件也得按 domain 拆 | issue + stack，split 已移除 |
| 17 | 审核队列里 issue 优先 | 交付时长没有变化（瓶颈是在线时段，不是排队） | 去掉了 |
| 18 | 自主轮次：roadmap 队列 + research/critic 角色 | 只在一次 dogfooding 里用过，队列留下遗留状态；是"一个人让机器排活"，与多开发者前提无关 | 已移除；评审能力在 bench 的 critic 配置里单独测 |

## 6. 外部依据

只列直接影响了设计的来源。arXiv 条目是标题 + 摘要级核对，GitHub 项目是描述级核对。

| 来源 | 支持或反驳了什么 |
| --- | --- |
| arXiv 2611.33893（UIUC，并行子 agent 构建仓库） | +1–5 分、成本最高 3.8 倍、复跑波动约 7 分 → 不加子 agent 层级；改架构前先建 bench、重复 ≥ 3 次 |
| arXiv 2607.03691 *Don't Blame the LLM*（harness 决定质量） | 控制面是可以独立优化的一层 |
| UTBoost、SWE-Bench+、SWE-bench Live | 测试本身可能是弱的或泄漏的 → "门禁通过 ≠ 改对"（C1、C2），实现方不出验收判据，bench 用隐藏测试 |
| `uber/submitqueue`、`bors-ng`、`funador/claude-code-merge-queue` | 主干吞吐靠批次 + 投机验证，不靠加 CI 槽位 → 合并队列先评估现成实现再自研（T1） |
| SWE-ReX、SPACE、arrakis | 沙箱和网络隔离是运行时的职责，不进控制面（S1–S4） |
| pequalnp.com 的 agent 舰队（2026-11-24 公开页面） | 采纳了：死路随任务下发、放弃要带枚举原因、每 handle 并发上限 + 冷却、基础设施故障第三态、租约 + 心跳 + "别人已结就停手"；没采纳：单一 oracle 足以判定正确性 |
