#!/usr/bin/env python3
"""Project-local Codex hooks with user-local Bark credentials."""
import argparse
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

STATE = Path.home() / ".bark-notify"
RECEIPTS = Path(tempfile.gettempdir()) / ("bark-notify-receipts-" + str(os.getuid()))


def notify(cfg, event, identity=None):
    if identity is None:
        push(cfg, event)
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
            return
        push(cfg, event)
        receipt.write("sent")
        receipt.flush()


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
    selected = args.events.split(",") if args.events else original.get("events", ["stop", "approval", "question", "error"])
    if not selected or any(e not in EVENTS for e in selected):
        raise ValueError("事件必须是 stop,approval,question,error 的子集。")
    strip_owned(doc, cfg)
    token = original.get("token") or secrets.token_hex(16)
    cfg = {"enabled": True, "token": token, "events": list(dict.fromkeys(selected)),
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


def push(cfg, event):
    key = bark_key()
    payload = {"device_key": key, "title": cfg["name"], "body": LABELS[event], "group": cfg["group"]}
    request = urllib.request.Request("https://api.day.app/push",
                                     json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
    # Never follow a redirect carrying the secret.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=3) as response:
        result = json.load(response)
    if result.get("code") != 200:
        raise ValueError("Bark 未接受通知。")


def hook(args):
    data = json.load(sys.stdin)
    root = Path(args.root).resolve()
    cfg = read(project_file(root), {})
    if not cfg.get("enabled") or cfg.get("token") != args.token or args.event not in cfg["events"]:
        return
    if root not in (Path(data["cwd"]).resolve(), *Path(data["cwd"]).resolve().parents) or data.get("hook_event_name") != EVENTS[args.event][0]:
        return
    if args.event == "stop" and data.get("stop_hook_active"):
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
    turn = data.get("turn_id")
    identity = json.dumps([str(root), data.get("session_id"), turn, args.event]) if turn else None
    notify(cfg, args.event, identity)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["enable", "disable", "configure", "status", "test", "hook"])
    parser.add_argument("--root")
    parser.add_argument("--events")
    parser.add_argument("--name")
    parser.add_argument("--group")
    parser.add_argument("--token")
    parser.add_argument("--event", choices=EVENTS)
    args = parser.parse_args()
    if args.action == "hook":
        try:
            hook(args)
        except Exception:
            pass
        print("{}")
        return 0
    try:
        root = Path(args.root).resolve() if args.root else root_for(Path.cwd())
        cfg = read(project_file(root), {})
        if args.action == "status":
            print(json.dumps({"root": str(root), **compatibility(),
                              "key_configured": bool(os.environ.get("BARK_KEY")) and not any(c.isspace() for c in os.environ["BARK_KEY"]),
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
