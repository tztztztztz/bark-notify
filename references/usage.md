# macOS 使用说明

需要 Python 3.8+。将整个 Skill 目录复制到 ~/.agents/skills/bark-notify，重启 Codex。

## 配置 Bark Key

在 Codex 启动环境中设置 BARK_KEY。若从系统终端启动 Codex，可在启动前执行：

```zsh
read -rs "BARK_KEY?Bark Key: "
echo
export BARK_KEY
```

对于桌面应用，应确保其启动环境及 Hook 进程均继承 BARK_KEY。使用 status 检查当前环境是否已配置 Key。Hook 直接通过 HTTPS 调用 Bark 官方 API，无需后台发送程序。

## 项目命令

在 Codex 中调用：

- $bark-notify enable
- $bark-notify disable
- $bark-notify configure --events stop,approval
- $bark-notify test
- $bark-notify status

也可在系统终端进入项目后运行：

```zsh
python3 ~/.agents/skills/bark-notify/scripts/bark_notify.py enable --root "$PWD"
```

非 Git 项目通过 --root 显式指定根目录。安装或修改 Hook 后重启 Codex，使用 /hooks 审核信任。项目 Hook 配置和状态写入项目 .codex 目录和 ~/.bark-notify。已有 Hook 会合并，配置会备份。移动 Skill 目录后重新 enable。

configure 支持 --name、--group 和 --events。事件包括 stop（本轮结束或等待指示）、approval（PermissionRequest）、question（PreToolUse）、error（Bash 非零退出）。事件覆盖取决于 Codex Hook 支持，要求 CLI 0.173.0+ 且 hooks 已开启。

## 通知发送

Hook 异步执行，通过 HTTPS POST 请求 https://api.day.app/push，每次请求超时为 1.6 秒，遇到暂时性网络错误或 HTTP 408、429、500、502、503、504 时在 0.2 秒后重试一次。临时目录中的发送回执用于同一项目、会话、轮次及事件去重，只记录成功发送状态。标题保留项目名，正文最多 10 个字符。脚本在本机根据本轮最后回复或工具参数匹配主题和状态，使用预设短语生成摘要。无法识别时回退到通用提示或本轮耗时。不会转发原始回复、命令或参数。Key 仅用于 API 请求。

test 直接发送测试通知，成功表示 Bark API 已接受。Hook 发送失败时不会打断 Codex 工作，可使用 test 检查凭证和网络。

旧版已安装 Hook 使用相同脚本入口，更新 Skill 后即可直接发送。若之前启动过旧版后台发送程序，可在更新后停止该进程。

## 当前项目的发送环境

默认通过 http://127.0.0.1:17890 代理发送 HTTPS 请求。可用 BARK_PROXY 指定其他代理，设为空字符串表示直连。Hook 进程未继承 BARK_KEY 时，脚本会从用户主目录启动一次 /usr/bin/zsh -ic，在交互式环境中重新执行已验证的 Hook。若仍缺少 Key，请在启动 Codex 的环境中设置 BARK_KEY。

查看 ~/.bark-notify/delivery.jsonl 排查投递问题。accepted 表示 API 已接受，duplicate 表示同轮已成功发送，retry 表示即将重试，missing_key 表示缺少密钥，failed 表示发送失败。日志不保存密钥或请求内容。网络超时后若服务端已接收但响应丢失，重试仍可能导致重复推送。

## 完成通知时长

默认只在本轮耗时严格超过 5 分钟时推送 Stop。按当前轮次的开始和结束时间计算，包含工具运行和等待时间，不累计历史轮次。若结束记录尚未写入，则用当前时间计算。找不到本轮时间时跳过推送并记录 unknown_duration。短任务记录 short_turn。授权、提问、错误和手动 test 不受影响。

在项目根目录运行 `uv run .agents/skills/bark-notify/scripts/bark_notify.py configure --min-minutes 10` 可改为超过 10 分钟才通知。参数为非负整数，0 表示每轮结束都通知。单独修改时长立即生效，无需重启。使用 status 查看 min_minutes。
