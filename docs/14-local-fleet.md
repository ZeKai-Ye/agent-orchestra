# 14 · 本机多 agent 实战手册

这份文档只讲一件事：**在你自己的项目里，怎么让 N 个 CLI agent 并行干活。** 设计理由在其它文档，这里只讲命令。命令在 Windows + Python 3.12 + git 2.51 上实跑过；没跑过的标注"未验证"。

下面用 `$O` 表示 agent-orchestra 的目录，用 `$P` 表示你的项目：

```powershell
$O = "E:\opencode-playfield\projects\agent-orchestra"
$P = "E:\opencode-playfield\projects\<your-project>"
$env:PYTHONPATH = "$O\src"
```

---

## 1. 一次性准备（每个项目做一次）

```powershell
cd $P
git init                                            # 仓库必须自包含
python -m orchestra.cli --repo . init
git add -A; git commit -m "chore: orchestra init"   # 必须先提交，否则第一个门判越界
```

然后补两样东西，否则门禁一定失败：

1. **已签字的 intent**：`ledger/intents/I-0001.md`，front-matter 里写 `signed: true`，正文写清"要解决什么、什么算完成"。
2. **门禁命令**：`config/orchestra.toml` 的 `[gates]`。

```toml
[gates]
impl = ["python -m compileall -q src"]                     # 每轮结束时跑，要快
merge = ["python -m unittest discover -s tests -t ."]      # 合并前跑，全量
```

---

## 2. 切任务：并行度来自路径租约，不来自 CPU

- 一条任务 = 对若干路径的一组租约（`--paths src/parser`）。
- 两个任务路径重叠 → 第二个 claim 得到**退出码 3**（租约冲突），不排队。
- WIP 满、同一 holder 超上限、预算用完、冷却中 → **退出码 5**（准入拒绝），带 `reason`。
- 所以要**按目录或模块切**，一条任务一个"不会同时被别人改"的文件集。

```powershell
python -m orchestra.cli --repo . task new --title "parser: 支持嵌套括号" --paths src/parser --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_parser -k nested|嵌套用例通过"
python -m orchestra.cli --repo . task new --title "cli: 新增 dry-run 开关" --paths src/cli.py --intent I-0001 `
  --acceptance "A1|check|python -m unittest tests.test_cli -k dry_run|dry-run 用例通过"
```

`--acceptance` 必填（`--no-acceptance` 是显式弃权，但这样的任务过不了 merge 门）。

---

## 3. 起 N 个 worker

**`-Model` 必填**，`-Repo` 指向你的项目（不传则默认是 agent-orchestra 自己）：

```powershell
& "$O\scripts\local-fleet.ps1" -Repo $P -Agents 3 -Rounds 2 -Model opencode-go/deepseek-v4-pro
& "$O\scripts\local-fleet.ps1" -Repo $P -Agents 3 -Model opencode-go/deepseek-v4-pro -DryRun  # 只打印，不启动
& "$O\scripts\local-fleet.ps1" -Repo $P -Agents 2 -Model auto   # 显式接受 agent 默认模型（会警告）
```

每个 worker 是一条独立的后台 `orchestra loop --holder worker-i`：领任务 → 建 worktree → 调 `scripts/agent_run.py` → agent 干活并提交 → 跑 `impl` 门 → 过则进 `review`，不过则回 `proposed` 并留下死路原因。

```powershell
& "$O\scripts\local-fleet.ps1" -Repo $P -Status   # status + 任务 + 租约 + 每个 worker 的 pid 与模型
& "$O\scripts\local-fleet.ps1" -Repo $P -Logs     # 每个 worker 日志最后 15 行
& "$O\scripts\local-fleet.ps1" -Repo $P -Stop     # 写 .orchestra/STOP，跑完当前轮后退出
```

**N 取多少？** 瓶颈通常不是 CPU，而是 agent 的 API 速率和"路径不相交的任务有几条"。2–4 个比较合适；任务不够时多起的 worker 只会拿到退出码 5 然后空转。想压满就加 `-Rounds`，不是加 `-Agents`。

`-Timeout` 默认 1800 秒，是单次 agent 调用的上限，超时按 `out_of_time` 记，会进冷却。

---

## 4. 选 agent 和模型

- 不传 `-Agent` 时按顺序探测：OpenCode 桌面版自带的 `opencode-cli.exe`（`%LOCALAPPDATA%\Programs\ai.opencode.desktop\resources\`，不在 PATH 上）→ PATH 上的 `opencode` / `claude` / `codex` / `gemini`。
- 模型 id 会对照 `opencode models` 校验，拼错当场报错。
- **模型目录是动态的**：同一台机器前后返回过 81 和 96 个模型，provider 组成也变过。以命令输出为准，不要写死。
- **名字和后端不一定对应**：如果设了 `ANTHROPIC_BASE_URL` 之类的环境变量指向别的兼容端点，`anthropic/*` 的请求会落到那里。

换别的 CLI（参数映射在 `scripts/agent_run.py`）：

| `-Agent` | 实际调用 | 状态 |
| --- | --- | --- |
| `opencode`（默认） | `run --auto <prompt>` | 端到端实测通过 |
| `claude` | `-p <prompt> --permission-mode <mode>` | 未验证 |
| `codex` | `exec --skip-git-repo-check <prompt>` | 未验证 |
| `gemini` | `-p <prompt> --skip-trust --approval-mode <mode>` | 本机实测时个人版已停用（`IneligibleTierError`） |
| 其它可执行文件 | prompt 作为最后一个参数 | 未验证 |

没验证过的组合先看一眼 argv 和 prompt：

```powershell
python "$O\scripts\agent_run.py" .orchestra\briefs\T-0001.json --dry-run
python "$O\scripts\agent_run.py" .orchestra\briefs\T-0001.json --print-prompt
```

---

## 5. 单个 agent 手动跑

```powershell
python -m orchestra.cli --repo . loop --once --holder me `
  --agent-cmd "python $O\scripts\agent_run.py {brief} -m <模型 id>"
```

agent 入口必须写**绝对路径**：worktree 里检出的是 main 上的文件。没有 `-m` 时 `agent_run.py` 会在 stderr 警告。

---

## 6. 收结果

- agent 的提交在独立 worktree（`.orchestra/worktrees/T-0002`）和分支 `agent/<lineage>/T-0002` 上，`main` 不动。
- 过了 `impl` 门的任务停在 `review`，**不会**自动合并。

```powershell
git -C .orchestra/worktrees/T-0002 log --oneline -3
git -C .orchestra/worktrees/T-0002 diff main --stat
python -m orchestra.cli --repo . gate run --task T-0002 --stage merge --worktree .orchestra/worktrees/T-0002
```

merge 门退出 0 之后，合并与状态推进由你决定（外部加入模式下可用 `orchestra merge`，它只自动放行 T0，见 [12](12-join.md) §3）。第一个分支合并后，其它并行分支要人工 rebase。

---

## 7. 故障处置

| 症状 | 原因 | 处置 |
|---|---|---|
| 退出码 3 | 路径被别的任务租着 | 切分任务，或等对方释放 |
| 退出码 5 + `wip_limit` / `holder_limit` / `budget_exceeded` / `cooldown` | 准入拒绝 | `status --json` 看 `reason`；预算用 `budget set` 调 |
| 退出码 5 + `suspended` | 该任务为断联的原持有者保留中 | 等宽限期，或让对方 `task resume` |
| `agent failed` | agent 退出码非 0（没配好、额度耗尽、超时） | `-Logs` 看输出；死路里有记录 |
| `gate failed: intent` | 缺 `ledger/intents/I-xxxx.md` 或没写 `signed: true` | 补 intent，这是仓库没准备好 |
| 任务卡在 `in_progress`、进程没了 | worker 被杀、断电、合盖 | 等 TTL（`[lease] default_ttl`，秒）后 `lease reap`；同一 holder 宽限期内可 `task resume` |
| 日志为空 | 后台 Python 的 stdout 块缓冲，强杀时丢失 | 用 `python -u`，或直接看 worktree 的 git 状态 |

---

## 8. 一天的工作流

1. 早上：`roadmap check`，挑 2–3 条互不冲突的条目 `roadmap promote` 成任务。
2. 上午：起编队，去干别的。
3. 中途：`-Status` 看是否有退出码 5 堆积（说明任务切分有问题）。
4. 下午：收 `review`，读 diff、跑 merge 门、签字、合并。
5. 收工：`report --hours 8` 并提交（[15](15-session-report.md)）。

---

## 9. 别指望它做的事

不判断语义正确性、不自动合并、不做沙箱、不防逻辑冲突。完整清单见 [00-limitations.md](00-limitations.md)。多机协作走 [12-join.md](12-join.md)。

---

## 10. 实测记录

在临时仓库 `fleet-smoke` 上跑通的链路：

```
task new (world.txt) → loop --once → claim → worktree → agent_run.py
  → opencode-cli run --auto <prompt>  (156 s)
  → commit a8657c7 "Append task line to world.txt"
  → impl 门：intent 检查失败（临时仓库没有 intent）→ 任务回 proposed，死路记一笔
```

这证明的是**接线正确**：brief → prompt → agent → 提交 → 门禁判定全链路真实发生。门禁失败是因为临时仓库没准备 intent，正好说明门在起作用。
