# Shiro

一个面向离线 CTF Reverse 练习的单 Agent 运行器。输入题面和已导出的文本报告。模型通过检索和按行回读收集证据，宿主控制轮数、时间和 token，并在本地校验一次答案。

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
