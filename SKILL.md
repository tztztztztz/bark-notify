---
name: bark-notify
description: Manage project-local Codex Bark notifications with direct HTTPS delivery from hooks.
---

# Bark 项目通知

使用当前目录运行 `scripts/bark_notify.py`，支持 enable、disable、configure、test、status。先阅读 [操作说明](references/usage.md)。

- 仅在用户明确要求开启时执行 enable；test 直接发送测试通知，不安装 Hook。
- Hook 和 test 从环境变量 BARK_KEY 获取 Key，通过 HTTPS 请求 Bark 官方 API。非交互 Hook 缺少 Key 时会尝试从交互式 zsh 继承环境。不要请求用户在聊天中提供 Key，不读取凭证文件，不输出 Key。
- 根据 Git 根目录或最近的项目 .codex 目录选择项目，明确的非 Git 项目使用 --root。
- enable、configure 前检查 BARK_KEY 是否已设置；缺失时提示用户在 Codex 启动环境中设置。status 仅显示 Key 是否可用。
- 可查看 ~/.bark-notify/delivery.jsonl 中的脱敏发送状态。若操作因权限或网络问题失败，报告具体状态。
- 启用后重启 Codex 并通过 /hooks 审核信任。不要修改全局 Hooks、权限或信任配置。
- test 成功表示 Bark API 已接受通知。
- Stop 默认仅在本轮严格超过 5 分钟时通知。configure --min-minutes N 设置非负整数分钟，0 表示每轮通知。单独修改时长无需重启。
