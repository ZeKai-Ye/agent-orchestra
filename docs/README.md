# 文档地图

先读 [01 整体架构](01-architecture.md)，再读 [00 局限](00-limitations.md)。其余每篇展开架构里的一层，或者讲怎么量、怎么用、怎么改。

| 文件 | 回答什么 |
| --- | --- |
| [00-limitations.md](00-limitations.md) | 现在做不到什么？按风险排序、带编号的唯一清单 |
| [01-architecture.md](01-architecture.md) | **整体架构**：要解决的问题、四层、一个任务的全过程、组件、契约、不变量、设计取舍、下一步 |
| [02-protocol.md](02-protocol.md) | 单机层：存了什么、状态机、租约与准入、死路、验收标准、断联 |
| [03-gates-and-trust.md](03-gates-and-trust.md) | 裁判层：门禁顺序、风险分档、两种签名、信任边界 |
| [04-loop.md](04-loop.md) | supervisor 循环：每轮的硬约束、轮内续期、token 计量 |
| [05-multi-developer.md](05-multi-developer.md) | 跨开发者层：board、issue、stack，以及选型的依据 |
| [06-bench.md](06-bench.md) | 测量层：任务集基准与多开发者模拟 |
| [07-operations.md](07-operations.md) | 操作手册：准备、切任务、跑 agent、合并、故障、会话报告 |
| [08-development.md](08-development.md) | 开发指南：常见改动、测试规矩、发布与 ADR、试过又改掉的做法、外部依据 |

## 规则

- 架构变了改 `01`；某一层的行为变了改对应的 `02`–`06`；新增或解决一条局限改 `00`。
- 版本流水只写在 [CHANGELOG.md](../CHANGELOG.md)，文档里不重复"哪一版加了什么"。研究过程不进文档，只留结论和依据。
- 文档和代码冲突时以代码为准，并修正文档。冻结的决定在 [adr/](../adr/)。
- 其它文档提到局限时只写 `00` 的编号，不各写一份。

## 旧编号对照（2026-11-30 之前）

CHANGELOG 和 ADR 里引用的旧文档已经合并：

| 旧文档 | 现在在 |
| --- | --- |
| 01 可行性审核、05 指标与容量、06 参考、09 pequalnp 案例 | [01](01-architecture.md) §8、[08](08-development.md) §6 |
| 02 架构 | [01](01-architecture.md) |
| 03 数据模型、13 断联 | [02](02-protocol.md) |
| 04 门禁与安全 | [03](03-gates-and-trust.md) |
| 07 实现记录 | 组件与测试证据在 [01](01-architecture.md) §5、§7；试过又改掉的在 [08](08-development.md) §5 |
| 08 开发指南 | [08](08-development.md) |
| 10 循环 | [04](04-loop.md) |
| 11 自主轮次、12 外部加入 | 功能已移除（[08](08-development.md) §5 第 15、18 条） |
| 14 本机编队、15 会话报告 | [07](07-operations.md) |
| 16 基准 | [06](06-bench.md) |
| 17 多开发者方向 | [05](05-multi-developer.md) |
