#!/usr/bin/env python3
"""Project-local Codex hooks with user-local Bark credentials."""
import argparse
from datetime import datetime
import hashlib
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import stat
import time
import urllib.request
import urllib.error
import ssl

DEFAULT_MIN_MINUTES = 5
STATE = Path.home() / ".bark-notify"
RECEIPTS = Path(tempfile.gettempdir()) / ("bark-notify-receipts-" + str(os.getuid()))


def notify(cfg, event, identity=None):
    if identity is None:
        push(cfg, event)
        log_event(event, "accepted")
        return

    RECEIPTS.mkdir(mode=0o700, exist_ok=True)
    info = RECEIPTS.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("通知回执目录权限无效。")

    # Serialize duplicate hooks for the same event. Record only successful pushes.
    with (RECEIPTS / digest(identity)).open("a+") as receipt:
        fcntl.flock(receipt, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt.seek(0)
        if receipt.read() == "sent":
            log_event(event, "duplicate")
            return
        push(cfg, event)
        receipt.write("sent")
        receipt.flush()
    log_event(event, "accepted")


EVENTS = {
    "stop": ("Stop", None),
    "approval": ("PermissionRequest", None),
    "question": ("PreToolUse", "^request_user_input$"),
    "error": ("PostToolUse", "^Bash$"),
}
LABELS = {"stop": "本轮结束或等待指示", "approval": "需要授权",
          "question": "准备请求用户输入", "error": "检测到命令异常",
          "test": "测试通知"}


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=8)


def root_for(path):
    path = Path(path).resolve()
    try:
        result = run("git", "rev-parse", "--show-toplevel", cwd=path)
        if result.returncode == 0:
            return Path(result.stdout.strip()).resolve()
    except FileNotFoundError:
        pass
    return next((p for p in (path, *path.parents) if p != Path.home() and (p / ".codex").is_dir()), path)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def project_file(root):
    return STATE / "projects" / (digest(str(root)) + ".json")


def read(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def compatibility():
    try:
        version = run("codex", "--version").stdout.strip()
        features = run("codex", "features", "list").stdout
        enabled = bool(re.search(r"^hooks\s+\S.*\s+true\s*$", features, re.M))
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", version)
        supported = bool(match and tuple(map(int, match.groups())) >= (0, 173, 0) and enabled)
        return {"os": platform.system(), "codex": version, "hooks_enabled": enabled,
                "supported": supported}
    except (OSError, subprocess.TimeoutExpired):
        return {"os": platform.system(), "supported": False}


def bark_key():
    key = os.environ.get("BARK_KEY", "")
    if not key or any(c.isspace() for c in key):
        raise ValueError("请在启动 Codex 的环境中设置有效的 BARK_KEY。")
    return key


def command(root, token, event):
    args = [sys.executable, str(Path(__file__).resolve()), "hook",
            "--root", str(root), "--token", token, "--event", event]
    if os.name == "nt":
        # Codex Windows command hooks use PowerShell.
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    return shlex.join(args)


def load_hooks(root):
    path = root / ".codex" / "hooks.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("拒绝修改符号链接配置。")
    doc = read(path, {"hooks": {}})
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks"), dict):
        raise ValueError("hooks.json 结构无效。")
    return path, doc


def strip_owned(doc, cfg):
    if not cfg:
        return
    for event, groups in list(doc["hooks"].items()):
        owned = cfg.get("handlers", {}).get(event)
        if not owned:
            continue
        for group in list(groups):
            handlers = group.get("hooks", [])
            remaining = [h for h in handlers if h != owned]
            if remaining != handlers:
                if remaining:
                    group["hooks"] = remaining
                else:
                    groups.remove(group)
        if not groups:
            del doc["hooks"][event]


def local_exclude(root):
    try:
        tracked = run("git", "ls-files", "--", ".codex/hooks.json", cwd=root)
    except FileNotFoundError:
        return
    if tracked.returncode != 0:
        return
    if tracked.stdout.strip():
        print("注意：hooks.json 已被 Git 跟踪，请勿提交本机 Hook 修改。")
        return
    result = run("git", "rev-parse", "--git-path", "info/exclude", cwd=root)
    if result.returncode == 0:
        path = root / result.stdout.strip()
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_text() if path.exists() else ""
        pattern = "/.codex/hooks.json"
        if pattern not in old.splitlines():
            with path.open("a") as f:
                f.write("\n" + pattern + "\n")


def save_hooks(path, doc, root):
    if path.exists() and read(path) == doc:
        return
    if path.exists():
        backup = STATE / "backups" / digest(str(root)) / (str(time.time_ns()) + ".json")
        write(backup, read(path))
    write(path, doc)


def configure(root, args):
    file = project_file(root)
    cfg = read(file)
    path, doc = load_hooks(root)
    if args.action == "disable":
        if cfg:
            cfg["enabled"] = False
            write(file, cfg)
            strip_owned(doc, cfg)
            if path.exists():
                save_hooks(path, doc, root)
        print("当前项目已关闭。")
        return
    bark_key()
    if not compatibility()["supported"]:
        raise ValueError("未确认当前版本支持 Hooks。请检查 codex features list 并升级到受支持版本。")
    if args.action == "configure" and not (cfg and cfg.get("enabled")):
        raise ValueError("请先开启项目通知。")
    original = cfg or {}
    minutes = args.min_minutes
    if minutes is None:
        minutes = original.get("min_minutes", DEFAULT_MIN_MINUTES)
    if minutes < 0:
        raise ValueError("最短通知时长不能为负数。")
    if args.action == "configure" and not (args.name or args.group or args.events):
        original["min_minutes"] = minutes
        write(file, original)
        print(f"完成通知阈值已设为 {minutes} 分钟，立即生效。")
        return
    selected = args.events.split(",") if args.events else original.get("events", ["stop", "approval", "question", "error"])
    if not selected or any(e not in EVENTS for e in selected):
        raise ValueError("事件必须是 stop,approval,question,error 的子集。")
    strip_owned(doc, cfg)
    token = original.get("token") or secrets.token_hex(16)
    cfg = {"enabled": True, "token": token, "events": list(dict.fromkeys(selected)),
           "min_minutes": minutes,
           "name": args.name or original.get("name", root.name),
           "group": args.group or original.get("group", "Codex/" + root.name + "-" + digest(str(root))[:8]),
           "handlers": {}}
    for event in cfg["events"]:
        hook_event, matcher = EVENTS[event]
        handler = {"type": "command", "command": command(root, token, event),
                   "timeout": 5, "async": True}
        group = {"hooks": [handler]}
        if matcher:
            group["matcher"] = matcher
        doc["hooks"].setdefault(hook_event, []).append(group)
        cfg["handlers"][hook_event] = handler
    local_exclude(root)
    save_hooks(path, doc, root)
    write(file, cfg)
    print("当前项目配置完成。重新启动 Codex，并在 /hooks 审核信任。")


# Only curated phrases leave the machine. Never forward raw text or commands.
TOPICS = (
    ("通知", r"bark|通知|推送"),
    ("草图", r"clipasso|草图|素描"),
    ("模型训练", r"训练|training"),
    ("模型下载", r"模型下载|下载模型|权重下载"),
    ("视频", r"视频|mp4|ffmpeg"),
    ("实验", r"实验|experiment"),
    ("报告", r"报告|report"),
    ("依赖", r"依赖|uv (add|sync)|pip install|npm install"),
    ("部署", r"部署|deploy"),
    ("构建", r"编译|构建|cmake|build"),
    ("测试", r"测试|pytest|unittest|(?<![\w-])tests?(?![\w-])"),
    ("代码提交", r"提交代码|git (commit|push)"),
    ("仓库", r"仓库|git clone"),
    ("下载", r"下载|curl|wget|download"),
    ("文件删除", r"删除|\brm\b"),
    ("数据库", r"数据库|sql"),
    ("文档", r"文档|readme"),
    ("配置", r"配置|设置|config"),
    ("代码", r"代码|重构|bug|code"),
)


def summary(event, data, elapsed=None):
    if event == "stop":
        text = data.get("last_assistant_message") or ""
    else:
        inputs = data.get("tool_input") or {}
        text = json.dumps(inputs, ensure_ascii=False)
    matches = [(match.start(), i, name) for i, (name, pattern) in enumerate(TOPICS)
               for match in [re.search(pattern, text, re.I)] if match]
    topic = min(matches)[2] if matches else ""
    if event == "stop":
        if re.search(r"未完成|未能|无法完成|仍然失败|未通过|blocked|could not", text, re.I):
            return (topic or "任务") + "未完成"
        if re.search(r"需要你|请确认|请选择|等待确认", text):
            return (topic or "任务") + "待确认"
        if re.search(r"失败|出错|failed", text[:100], re.I):
            return (topic or "任务") + "需检查"
        for pattern, result in (
            (r"已修复|修复了|修好了|fixed", "已修复"),
            (r"已更新|已调整|已修改|已配置|已设置|已改为|updated", "已更新"),
            (r"已生成|已导出|generated", "已生成"),
            (r"完成|成功|通过|completed|success", "已完成"),
        ):
            if re.search(pattern, text[:250], re.I):
                return (topic or "任务") + result
        if not topic and elapsed is not None and 60000 <= elapsed < 600000000:
            return f"本轮用时{elapsed // 60000}分钟"
        return (topic or "本轮") + "已结束"
    if event == "question":
        for pattern, label in (("格式", "请选择格式"), ("方案", "请选择方案"),
                               ("路径|目录", "请确认路径"), ("时间", "请确认时间")):
            if re.search(pattern, text):
                return label
    if topic:
        return topic + {"approval": "待授权", "question": "待确认", "error": "失败"}[event]
    return LABELS[event]


def push(cfg, event):
    key = bark_key()
    payload = {"device_key": key, "title": cfg["name"], "body": cfg.get("summary", LABELS[event])[:10], "group": cfg["group"]}
    request = urllib.request.Request("https://api.day.app/push",
                                     json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
    # Never follow a redirect carrying the secret.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    proxy = os.environ.get("BARK_PROXY", "http://127.0.0.1:17890")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"https": proxy} if proxy else {}), NoRedirect())
    for attempt in range(2):
        try:
            with opener.open(request, timeout=1.6) as response:
                result = json.load(response)
            break
        except urllib.error.HTTPError as exc:
            if attempt or exc.code not in (408, 429, 500, 502, 503, 504):
                raise
            log_event(event, "retry", exc)
        except OSError as exc:
            if attempt or isinstance(getattr(exc, "reason", exc), ssl.SSLError):
                raise
            log_event(event, "retry", exc)
        time.sleep(0.2)
    if result.get("code") != 200:
        raise ValueError("Bark 未接受通知。")


def log_event(event, status, exc=None):
    # Never log request data, exception messages, environment values or tokens.
    record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "event": event, "status": status}
    if exc is not None:
        record["error"] = type(getattr(exc, "reason", exc)).__name__
        if isinstance(exc, urllib.error.HTTPError):
            record["http"] = exc.code
    try:
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
        with os.fdopen(os.open(STATE / "delivery.jsonl", flags, 0o600), "a") as stream:
            print(json.dumps(record), file=stream)
    except OSError:
        print(json.dumps(record), file=sys.stderr)


def turn_duration_ms(data):
    """Use only timing records for this turn, even when the session is resumed."""
    turn = data.get("turn_id")
    if not turn:
        return None
    path = Path(data.get("transcript_path") or "")
    if not path.is_file():
        session = data.get("session_id") or ""
        if not re.fullmatch(r"[a-fA-F0-9-]{36}", session):
            return None
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        path = next((home / "sessions").glob(f"*/*/*/rollout-*-{session}.jsonl"), None)
        if not path:
            return None
    start = None
    with path.open("rb") as stream:
        for line in stream:
            if b'"task_started"' not in line and b'"task_complete"' not in line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            event = record.get("payload", {})
            if record.get("type") != "event_msg" or event.get("turn_id") != turn:
                continue
            if event.get("type") == "task_complete" and event.get("duration_ms") is not None:
                if not data.get("last_assistant_message"):
                    data["last_assistant_message"] = event.get("last_agent_message") or ""
                return event["duration_ms"]
            if event.get("type") == "task_started":
                start = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).timestamp()
    # Stop may precede the final task_complete record.
    return round((time.time() - start) * 1000) if start is not None else None


def hook(args):
    data = json.load(sys.stdin)
    root = Path(args.root).resolve()
    cfg = read(project_file(root), {})
    if not cfg.get("enabled") or cfg.get("token") != args.token or args.event not in cfg["events"]:
        return
    if root not in (Path(data["cwd"]).resolve(), *Path(data["cwd"]).resolve().parents) or data.get("hook_event_name") != EVENTS[args.event][0]:
        return
    elapsed = None
    if args.event == "stop":
        if data.get("stop_hook_active"):
            return
        minutes = cfg.get("min_minutes", DEFAULT_MIN_MINUTES)
        if minutes:
            elapsed = turn_duration_ms(data)
            if elapsed is None or elapsed <= minutes * 60_000:
                log_event("stop", "unknown_duration" if elapsed is None else "short_turn")
                return
    if args.event == "error":
        response = data.get("tool_response")
        if isinstance(response, dict):
            code = response.get("exit_code", response.get("exitCode"))
            failed = isinstance(code, int) and code != 0
        else:
            failed = isinstance(response, str) and bool(re.search(r"(?m)^(?:Process exited with code|Exit code)\s*:?\s*[1-9]\d*\b", response))
        if not failed:
            return
    if not os.environ.get("BARK_KEY"):
        # Codex may launch hooks without the interactive zsh environment.
        if os.environ.get("BARK_ENV_RETRY") or not Path("/usr/bin/zsh").is_file():
            log_event(args.event, "missing_key")
            return
        log_event(args.event, "loading_zsh_environment")
        subprocess.run(
            ["/usr/bin/zsh", "-ic", 'exec "$@"', "bark-notify",
             sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
            input=json.dumps(data), text=True, cwd=Path.home(),
            env=dict(os.environ, BARK_ENV_RETRY="1"), timeout=4.6, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    turn = data.get("turn_id")
    identity = json.dumps([str(root), data.get("session_id"), turn, args.event]) if turn else None
    notify(dict(cfg, summary=summary(args.event, data, elapsed)), args.event, identity)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["enable", "disable", "configure", "status", "test", "hook"])
    parser.add_argument("--root")
    parser.add_argument("--events")
    parser.add_argument("--min-minutes", type=int, help="仅在本轮超过指定分钟数时推送完成通知，0 表示不限")
    parser.add_argument("--name")
    parser.add_argument("--group")
    parser.add_argument("--token")
    parser.add_argument("--event", choices=EVENTS)
    args = parser.parse_args()
    if args.action == "hook":
        try:
            hook(args)
        except BlockingIOError:
            log_event(args.event, "busy")
        except Exception as exc:
            log_event(args.event, "failed", exc)
        print("{}")
        return 0
    try:
        root = Path(args.root).resolve() if args.root else root_for(Path.cwd())
        cfg = read(project_file(root), {})
        if args.action == "status":
            print(json.dumps({"root": str(root), **compatibility(),
                              "key_configured": bool(os.environ.get("BARK_KEY")) and not any(c.isspace() for c in os.environ["BARK_KEY"]),
                              "min_minutes": cfg.get("min_minutes", DEFAULT_MIN_MINUTES),
                              "enabled": cfg.get("enabled", False),
                              "events": cfg.get("events", []), "group": cfg.get("group")},
                             ensure_ascii=False, indent=2))
        elif args.action == "test":
            push(cfg or {"name": root.name, "group": "Codex/" + root.name}, "test")
            print("Bark 已接受测试通知。")
        else:
            configure(root, args)
        return 0
    except ValueError as exc:
        # Only our controlled messages are safe; JSON parsing errors may include input.
        print("操作失败：" + (str(exc) if type(exc) is ValueError else "配置无效"), file=sys.stderr)
    except Exception:
        print("操作失败：请检查本地配置、权限或网络。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
