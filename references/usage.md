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

Hook 异步执行，通过 HTTPS POST 请求 https://api.day.app/push，网络超时为 3 秒。临时目录中的发送回执用于同一项目、会话、轮次及事件去重，只记录成功发送状态。通知内容仅包含项目名称、分组与事件类型，Key 仅用于 API 请求。

test 直接发送测试通知，成功表示 Bark API 已接受。Hook 发送失败时不会打断 Codex 工作，可使用 test 检查凭证和网络。

旧版已安装 Hook 使用相同脚本入口，更新 Skill 后即可直接发送。若之前启动过旧版后台发送程序，可在更新后停止该进程。
