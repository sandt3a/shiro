# Shiro

一个面向离线 CTF Reverse 练习的单 Agent 运行器。输入题面和已导出的文本报告。模型通过检索和按行回读收集证据，宿主控制轮数、时间和 token，并在本地校验一次答案。

## 离线工具箱

[Docker 工具箱](docker/toolbox/README.md) 提供 Ghidra 12.2 无头反编译、GDB、编译器、跟踪工具和 Python 3。首次构建需要联网。进入容器后直接用 `python3`，运行时默认断网。

```sh
scripts/toolbox build
scripts/toolbox test
scripts/toolbox run
```

工具箱供手动准备报告。现有 Agent 的只读工具权限保持不变。

## 会话管理

[现有会话管理器](docs/sessions.md) 使用 Claude Code，支持单会话、固定交接和 `--adaptive` 三种模式。默认不限制请求次数，所有阶段串行执行并共享时间与费用预算。

| 自适应会话 | 资源信息 | 达到 256 KiB 时 |
| --- | --- | --- |
| [当前实现](docs/sessions.md#自适应交接) | 每轮附上用量，达到 192 KiB 时提醒 | 拦下待发输入，暂存新增结果，用上一次已送达的上下文请求交接笔记 |
| [下一版规格，待实现](docs/spec.md#7-下一版自适应会话) | 模型按需调用 `resources()`，取消软提醒 | 等本轮工具全部返回，保留最后一批结果，收回其他工具，仅开放 `handoff` |

以下两条命令分别验证当前实现的自适应交接和固定两段交接。使用真实 Claude Code、断网 Docker 和模拟模型，不读取密钥。

```sh
uv run --offline --locked scripts/smoke_adaptive.py
uv run --offline --locked scripts/smoke_sessions.py
```

## 怎么判断改动是否有效

[开发基线与复核方法](benchmarks/README.md) 包含第 1 题的同条件对照和第 2 题的 140 次请求回放。对 Note，先看关键证据能否恢复，再比较主会话输入峰值和最终决策时的输入长度。回放只能估算窗口变化。[下一次实验的设计](docs/first-principles.md) 说明如何验证交接质量。

```sh
uv run --offline --locked scripts/score_baseline.py
uv run --offline --locked scripts/replay_window.py --full --after 50 --large-notes 1024
```

## FLARE-ON 2026 试跑

[前三题的自适应会话实测](docs/flare26-adaptive.md)记录了旧版 12 次请求、128 KiB 硬限制下的 DeepSeek Flash high 结果。第 1 题修复输出协议后通过。第 2、3 题耗尽请求。第 3 题强制交接后，输入从 50,795 降到 1,445 token，随后请求的行中约 91% 在上一段已经送达。

[单题准备步骤与实测记录](docs/flare26.md) 使用本地第 1 题的 HTML 文本。宿主只向模型 API 发送题面与选中的文本，工具容器断网且只读。模型不具备搜索互联网、访问 URL 或执行任意命令的动作。

准备好题目目录、本机 Python 镜像和项目根目录下的 `.apikey` 后运行以下命令。

```sh
uv run --offline shiro run cases/flare26-01 --docker --deepseek-flash --max-yuan 10
```

`--docker` 使用本机的 `python:3.13-alpine`，可通过 `--image` 指定已加载的镜像 ID。读取器不可用时不会切换到宿主执行。省略 `--docker` 会使用原有的进程内报告读取器。

`--deepseek-flash` 只使用 `.apikey` 和固定的 DeepSeek HTTPS 地址，显式启用 high 思考强度与 JSON 输出。思考和答案共用每轮最多 8,192 个输出 token，仍受总预算限制。单次费用上限默认为 10 元，预算按高峰价保守预留，详见 [预算说明](docs/spec.md#4-预算和终态)。`.apikey`、`cases/` 和 `runs/` 均已加入 Git 忽略列表。

## Claude Code Hook

[Raw + Note 同题对照](docs/note-comparison.md) 在 FLARE-ON 2026 第 1 题上做了两对真实试跑。首次读完后的主模型输入减少约 72%，两次回读后主会话平均输入峰值却增加了 12.6%。笔记功能保持可选，使用方法见 [按任务写笔记](docs/claude-hook.md#按任务写笔记)。

可选的 [PostToolUse Hook](docs/claude-hook.md) 保存 Read 和 Bash 的文本结果。它只在显式加载时生效。可用本机 Claude Code 和本地模拟服务验证下一轮请求的内容，测试不读取密钥。

```sh
uv run --offline scripts/smoke_claude_hook.py
```

## 零费用试跑

在项目根目录使用 uv 和 Python 3.11+ 执行以下命令。

```sh
uv run scripts/smoke.py
```

脚本在进程内模拟模型响应，使用 `examples/lotus` 的合成报告。关键行在首尾预览之外。预期经过搜索、回读和提交三轮，终端显示 `solved` 并打印运行目录。脚本中的 300 token 是模拟用量，不能用来衡量模型的解题能力或真实成本。

## 接入模型

配置一个支持 Chat Completions 的服务。下面以本机服务为例，模型名需与服务实际加载的名称一致。若服务需要认证，通过环境变量 `SHIRO_API_KEY` 提供密钥。

```sh
export SHIRO_BASE_URL=http://127.0.0.1:8000/v1
export SHIRO_MODEL=your-model
uv run shiro run examples/lotus --max-turns 6 --max-tokens 12000 --timeout 120
```

运行器向基址下的 `/chat/completions` 发送非流式请求。服务需接受 `max_tokens` 并返回文本决策和 `usage`。缺少用量时运行停止并标记为 `unknown`。输入 token 按 UTF-8 字节数粗估，最终以接口返回为准。超时会停止本地等待，服务端可能仍会计费。

**使用远程服务时，题面、文件名、报告片段和工作笔记会发送给该服务。** 参考摘要仅供宿主本地验答。运行记录含原文和候选答案，默认由 Git 忽略。

## 换一道题

准备一个含以下文件的目录，将命令中的 `examples/lotus` 换成该目录。

- `goal.md` 写入题目和答案格式。
- `reports/*.txt` 存放至少一份 UTF-8 报告。可以有多份，按文件名排序。
- `answer.sha256` 写入参考答案的 64 位十六进制 SHA-256 摘要。用 `printf '%s' '0047' | sha256sum | cut -d' ' -f1` 可生成示例摘要。换行、前导零与空格均影响验答。

首版在内存中保留每份报告的字节和行索引，适合能装入内存的报告集。

每次运行写入 `runs/<run_id>/`。先看 `result.json` 了解停止原因与成本，再按 `events.jsonl` 里的结果 ID 和行号对照 `artifacts/` 的原文。退出码 0 表示通过，1 表示答案错误、主动停止或预算耗尽，2 表示运行错误。

[设计意图](docs/intent.md) · [MVP 规格](docs/spec.md)
