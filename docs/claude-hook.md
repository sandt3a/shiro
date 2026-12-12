# Claude Code 工具结果回读测试

`scripts/claude_result_hook.py` 是独立的同步 [PostToolUse Hook](https://code.claude.com/docs/en/hooks#posttooluse)。它不改变 Shiro 的模型循环，也不会自动加载到其他 Claude Code 会话。

## 验证

在项目根目录运行 `uv run --offline scripts/smoke_claude_hook.py`。测试使用真实 Claude Code CLI 和仅监听本机的模拟 Messages 服务，分别触发一次 Read 和一次固定的 Bash 文本读取。每次使用临时工作目录。测试校验两轮请求都传入 high、原文逐字节落盘、第二次请求包含预览及路径，并检查随机尾标没有出现在第二次请求里。临时文件随后清理。

2026-12-13 在 Claude Code 2.1.346 上，两种工具各保存 3,643 字节，测试均通过。另用 DeepSeek Flash 的 [Anthropic 兼容接口](https://api-docs.deepseek.com/zh-cn/guides/anthropic_api/) 和 `--effort high` 做了一次仅开放 Read 的真实联调。输入为 FLARE-ON 2026 第 1 题的静态 HTML 报告。落盘内容与 16,048 字节的原文完全一致，模型正确返回了 Hook 生成的路径。该次联调不执行 HTML、不搜索网页、不求解或验答。Bash 只经过本地模拟服务验证。

## 单次启用

在 Shiro 根目录的 Bash 中执行。此示例只为当前进程加载 Hook，模型与认证沿用你已有的 Claude Code 配置。运行交互会话会按相应模型计费。

```bash
export SHIRO_HOOK_DIR="$PWD/runs/claude"
claude --effort high --settings '{
  "hooks": {
    "PostToolUse": [{
      "matcher": "^(Read|Bash)$",
      "hooks": [{
        "type": "command",
        "command": "uv run --offline --project \"$CLAUDE_PROJECT_DIR\" \"$CLAUDE_PROJECT_DIR/scripts/claude_result_hook.py\""
      }]
    }]
  }
}'
```

- 文本写入 `$SHIRO_HOOK_DIR/<session_id>/<tool_use_id>.txt`。只处理文本型 Read 及没有 stderr 的纯文本 Bash 输出。超过 2 KiB 时给模型前 160 个字符、字节数与文件路径。需要细节时用 Read 指定较小的 offset 和 limit 回读。
- 保存的是 Hook 收到的正文。上游若已截断，无法恢复原始进程的全部输出。工具或 Hook 失败时，原文仍可能进入上下文。这个功能不能充当脱敏或权限控制。
- 只在适合落盘的工作目录使用。日志可能包含敏感数据。测试没有改动全局设置，手动启用 Hook 也不会为 Claude Code 自动设置断网或人民币预算。
