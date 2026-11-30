# 07 · 操作手册

只讲命令：怎么在自己的项目上让 N 个 CLI agent 并行干活、怎么收结果、出问题怎么办。命令在 Windows + Python 3.12 + git 2.51 上跑过；没跑过的标注"未验证"。

```powershell
$O = "<agent-orchestra 路径>"
$P = "<你的项目>"
$env:PYTHONPATH = "$O\src"
```

## 1. 一次性准备

```powershell
cd $P
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"   # 必须先提交，否则第一个门把它算成越界
```

然后补两样东西，否则门禁一定失败：

1. **已签字的 intent**：`ledger/intents/I-0001.md`，front-matter 写 `signed: true`。
2. **门禁命令**：`config/orchestra.toml` 的 `[gates]`。

```toml
[gates]
impl = ["python -m compileall -q src"]                     # 每轮结束时跑，要快
merge = ["python -m unittest discover -s tests -t ."]      # 合并前跑，全量
```

多人协作时再配 `[domains.<名>] paths / owners`、`[coordination] cross_domain = "issue"`、`stack = true`，并把每个人的公钥放进 `handles/<人>.pub`（`orchestra handle add`）。

## 2. 切任务：并行度来自路径，不来自 CPU

一条任务 = 对若干路径的一组租约。路径重叠的第二个 claim 得到退出码 3，不排队。所以**按目录或模块切**，一条任务一个"不会同时被别人改"的文件集。

```powershell
python -m orchestra.cli --repo . task new --title "parser: 支持嵌套括号" --paths src/parser --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_parser -k nested|嵌套用例通过"
```

`--acceptance` 必填（`--no-acceptance` 是显式弃权，但这样的任务过不了 merge 门）。

多人时先在 board 上建号和预留（还没接进 loop，D7）：

```powershell
python -m orchestra.cli --repo . board new --title "..." --paths src/parser --author kai
python -m orchestra.cli --repo . board claim --task T-0013 --holder kai
python -m orchestra.cli --repo . board new --issue --title "金额改成整数分" --paths src/shop/cart.py src/billing/invoice.py --author kai
```

## 3. 跑 agent

单个：

```powershell
python -m orchestra.cli --repo . loop --once --holder me `
  --agent-cmd "python $O\scripts\agent_run.py {brief} -m <模型 id>"
```

N 个（`-Model` 必填）：

```powershell
& "$O\scripts\local-fleet.ps1" -Repo $P -Agents 3 -Rounds 2 -Model <模型 id>
& "$O\scripts\local-fleet.ps1" -Repo $P -Status   # 状态、任务、租约、每个 worker 的 pid 与模型
& "$O\scripts\local-fleet.ps1" -Repo $P -Logs     # 每个 worker 日志最后 15 行
& "$O\scripts\local-fleet.ps1" -Repo $P -Stop     # 写 .orchestra/STOP，跑完当前轮后退出
```

- agent 入口必须写**绝对路径**：worktree 里检出的是 main 上的文件（A3）。
- `{brief}` / `{worktree}` / `{task}` 每轮替换；`--agent-env KEY=VALUE` 只注入给 agent，不传给门禁。
- **N 取多少**：瓶颈通常是 API 速率和"路径不相交的任务有几条"，不是 CPU。2–4 个比较合适；任务不够时多起的 worker 只会拿到退出码 5 然后空转。
- `-Timeout` 默认 1800 秒，超时按 `out_of_time` 记，会进冷却。

## 4. 选 agent 和模型

不传 `-Agent` 时按顺序探测：OpenCode 桌面版自带的 `opencode-cli.exe` → PATH 上的 `opencode` / `claude` / `codex`。模型 id 会对照 `opencode models` 校验。模型目录是动态的，不要在脚本里写死（A4）。

| `-Agent` | 实际调用 | 状态 |
| --- | --- | --- |
| `opencode`（默认） | `run --auto <prompt>` | 端到端实测通过 |
| `claude` | `-p <prompt> --permission-mode <mode>` | 未验证 |
| `codex` | `exec --skip-git-repo-check <prompt>` | 未验证 |
| 其它可执行文件 | prompt 作为最后一个参数 | 未验证 |

没验证过的组合先看一眼 argv 和 prompt：`python "$O\scripts\agent_run.py" .orchestra\briefs\T-0001.json --dry-run`（或 `--print-prompt`）。

## 5. 收结果与合并

过了 `impl` 门的任务停在 `review`，在自己的 worktree 和分支 `agent/<lineage>/<task>` 上，`main` 不动。

```powershell
git -C .orchestra/worktrees/T-0002 diff main --stat
python -m orchestra.cli --repo . gate run --task T-0002 --stage merge --worktree .orchestra/worktrees/T-0002
python -m orchestra.cli --repo . merge --task T-0002                       # 只自动放行 T0
python -m orchestra.cli --repo . merge --task T-0002 --allow-risk --by kai  # T1，由人决定
```

T2 需要先 `approval issue`（带 `--prediction` 和 `--rollback`）。多人时，合并前作者和相关 owner 各签一次，再查还缺谁：

```powershell
python -m orchestra.cli --repo . board approve --task T-0013 --signer kai --sign-key ~/.ssh/id_ed25519 --head agent/x/T-0013
python -m orchestra.cli --repo . board check-merge --task T-0013 --author kai --head agent/x/T-0013   # 退出码 4 = 还缺签名
```

第一个分支合并后，其它并行分支要手动 rebase（T1）。

## 6. 故障处置

| 症状 | 原因 | 处置 |
| --- | --- | --- |
| 退出码 3 | 路径被别的任务租着（本地或 board） | 切分任务，或等对方释放 |
| 退出码 5 + `wip_limit` / `holder_limit` / `budget_exceeded` / `cooldown` | 准入拒绝 | `status --json` 看 `reason`；预算用 `budget set` 调 |
| 退出码 5 + `suspended` | 任务正为断联的原持有者保留 | 等宽限期，或让对方 `task resume` |
| 退出码 6 | 基础设施故障（git、agent 起不来） | 不是判负；修环境后重跑 |
| `gate failed: intent` | 缺 intent 或没写 `signed: true` | 补 intent |
| 任务卡在 `in_progress`、进程没了 | worker 被杀、断电、合盖 | 等 TTL 后 `lease reap`；同一 holder 在宽限期内可 `task resume` |
| 日志为空 | 后台 Python 的 stdout 块缓冲，强杀时丢失 | 用 `python -u`（O8） |

## 7. 留下记录：会话报告

跑完一轮，事实散在账簿、SQLite 事件、门禁结果和指标快照四个地方，原始日志对评审者是噪声。`orchestra report` 把它们收成一份 Markdown：

```powershell
python -m orchestra.cli --repo . report --hours 8          # 或 --since <ISO 时间>、--all
git add reports; git commit -m "log: session <日期>"
```

报告七节，顺序固定：当时的配置、数字、为什么失败（门禁失败步骤、死路原因、准入拒绝原因、agent 退出码）、任务账簿、时间线、给架构评审的信号、这份报告看不到的东西。信号只在样本 ≥ 3 时出现，而且每条都带推导它的数字；样本不足时只写"样本不足，不给结论"。报告不算费用、不含 diff、只覆盖本机这份 SQLite（O1、O2）。

`status --append` 可以把指标快照追加到 `.orchestra/metrics/snapshots.jsonl`，`trend` 看首尾差值。

## 8. 一天的工作流

1. 早上：切 2–3 条路径不相交的任务（多人时先在 board 上预留）。
2. 上午：起编队，去干别的。
3. 中途：`-Status` 看有没有退出码 5 堆积（说明任务切分有问题）。
4. 下午：收 `review`，读 diff、跑 merge 门、签字、合并。
5. 收工：`report --hours 8` 并提交。
