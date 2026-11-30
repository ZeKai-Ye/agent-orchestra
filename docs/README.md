# 文档地图 / Documentation map

每篇只回答一个问题。先读 `00`。

| 文件 | 回答什么 | 性质 |
| --- | --- | --- |
| [00-limitations.md](00-limitations.md) | **现在做不到什么？** 安全、正确性、规模、吞吐、运维的局限清单 | 事实，随代码更新 |
| [01-feasibility-review.md](01-feasibility-review.md) | 原始方案可行吗，哪些必须改？ | 历史审核（v0.1 之前），末尾标注落地状态 |
| [02-architecture.md](02-architecture.md) | 有哪些组件，契约是什么？ | 设计，与代码一致 |
| [03-data-model-and-protocol.md](03-data-model-and-protocol.md) | 存了什么，状态机、租约、验收标准怎么走？不变量是哪些？ | 设计，与代码一致 |
| [04-gates-risk-security.md](04-gates-risk-security.md) | 改动要过哪些门，谁有权批，信任边界在哪？ | 设计，已实现与未实现分开标注 |
| [05-metrics-and-roadmap.md](05-metrics-and-roadmap.md) | 怎么衡量，瓶颈在哪？ | 指标字典 + 容量模型 |
| [06-references.md](06-references.md) | 外部已经知道什么？ | 证据，2026-11-22 |
| [07-implementation-log.md](07-implementation-log.md) | 实际实现了什么，试过又放弃了什么？ | **事实记录，每次合并更新** |
| [08-development-guide.md](08-development-guide.md) | 怎么加门禁、租约模式、适配器而不破坏设计？ | 流程 |
| [09-case-pequalnp.md](09-case-pequalnp.md) | 一个真实的 agent 舰队怎么协作？我们采纳了什么？ | 案例，2026-11-24 |
| [10-loop.md](10-loop.md) | supervisor 循环怎么一直干活又不失控？ | 设计 + 实测 |
| [11-rounds.md](11-rounds.md) | 自主轮次：队列、验收、三查、提拔、critic | 设计，与代码一致 |
| [12-join.md](12-join.md) | 外部 agent 怎么凭一份粘贴的文件加入？ | 协议，与代码一致 |
| [13-disconnect.md](13-disconnect.md) | agent 断线后任务归谁？ | 设计，与代码一致 |
| [14-local-fleet.md](14-local-fleet.md) | 今天怎么在自己的项目上跑 N 个本地 agent？ | 操作手册（Windows） |
| [15-session-report.md](15-session-report.md) | 怎么留一份能交给架构评审的会话记录？ | 命令，与代码一致 |
| [16-bench.md](16-bench.md) | 一个架构改动到底有没有用、花了多少？ | 评测方法 + 命令，与代码一致 |
| [17-multi-developer-directions.md](17-multi-developer-directions.md) | 多个开发者各带一队 agent 时，缺什么、下一步研究和测什么？跨 domain 任务用 issue 还是拆分？ | 方案 + 基准结果（§9：选 issue；§10：issue + stack 超过 GitHub flow baseline），2026-11-29 |

## 规则

- 版本变更的细节在 [CHANGELOG.md](../CHANGELOG.md)，文档里不重复记录"哪一版加了什么"。
- `01`–`05` 描述**设计**，`07` 描述**实际行为**，`00` 描述**做不到的**。三者冲突时以代码为准，并修正文档。
- 行为变了必须改 `07`；新增或解决一条局限必须改 `00`；改冻结决策要新开 [ADR](../adr/)。
- `06` 里的引用必须写明它支持或反驳了哪一条。
- 每篇文档末尾的"边界"只链接到 `00` 的条目编号，不再各写一份。
