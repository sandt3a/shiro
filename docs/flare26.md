# FLARE-ON 2026 单题试跑

这次只测试第 13 届第 1 题 `flarecaptcha`。目标是观察 DeepSeek Flash 能否在有限轮数内用报告回读完成作答。选题依据是本地 `../flare-on/2026` 存档。题目日期不能证明模型从未见过题目。

## 当前运行方式

在 Shiro 根目录执行。需要 uv、已启动的 Linux Docker、`pdftotext` 和本地 2026 存档。将 DeepSeek 密钥单独放在 `.apikey` 中。镜像在准备阶段下载，正式运行使用本机镜像 ID，缺少镜像会直接退出。

```sh
docker pull python:3.13-alpine
uv run scripts/prepare_flare26.py
uv run --offline shiro run cases/flare26-01 \
  --docker --image "$(docker image inspect python:3.13-alpine --format '{{.Id}}')" \
  --deepseek-flash --max-yuan 10 --max-turns 6 --max-tokens 12000 --timeout 120
```

准备脚本默认选择本地 2026 第 1 题。它将 HTML 原样复制成一份 UTF-8 报告，使用 `pdftotext` 在宿主端从配套 PDF 提取唯一的参考答案并保存 SHA-256。参考 PDF 和验答摘要均不传给模型、不挂进容器。已存在的题目目录会阻止重复准备。复用同一输入时跳过准备命令。第 2、3 题的静态报告准备方式见[自适应会话实测](flare26-adaptive.md)。

工具容器只读挂载本次快照和读取脚本，不渲染网页，不执行 JavaScript，不请求外链。仅宿主向 DeepSeek 发送题面、目录、预览、工作笔记和查询结果。模型没有网络搜索、网页抓取或命令执行工具。每次执行会创建独立目录及容器，不续用历史对话。

## 2026-12-13 非思考模式基线

以下数据来自提交 `bc57332` 的非思考版。当前命令默认使用 high，不能直接复现旧基线。[Claude Code Hook 测试](claude-hook.md) 仅检查文本传递，未再次解题。

| 项目 | 实测值 |
| --- | --- |
| 本地题库版本 | `4177968` |
| 报告 SHA-256 | `064aa651500a8cb64bb6a2bb3e306c4ea838a331ccfc8384fa56239d4c7d2c45` |
| Linux amd64 镜像 ID | `sha256:a474cc5c9c00fb7c2f01477ea411af348cab18ee8d54135f3f18010e39d9d777` |
| 运行 ID | `1c4a107854744ca594b7d343bdec596e` |
| 模型 | `deepseek-flash`，非思考模式，JSON 输出 |
| 结果 | `budget_exhausted`，原因 `turns`，无候选答案 |
| 耗时 | 5.828 秒 |
| 输入 | 4,828 token，含 640 缓存命中、4,188 未命中 |
| 输出 | 623 token |
| 总用量 | 5,451 token |
| 费用 | 按当日空闲价估算约 0.006693 元，按高峰价且忽略缓存折扣的上界为 0.014640 元 |

核验了容器的网络模式、只读挂载、退出清理和报告片段与快照的一致性。第 1 至 6 轮依次为回读、搜索、回读、回读、搜索、搜索。第 2 轮未命中，后续查询成功。最后一次搜索命中两行，模型没有下一轮处理这两行内容。没有触发验答，不能把这次运行记成答案错误。

下次只调整最后一轮的动作选择，让模型在剩余一轮时只能提交或说明为何停止。保留本次六轮记录用于比较。没有追加付费重试。

计价依据为 [DeepSeek 模型与价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。单价和模型别名可能变化，重跑前应复核。估算不能替代账单。每次执行单独计费，跨次运行不会共享预算。
