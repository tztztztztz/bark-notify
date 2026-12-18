---
name: bark-notify
description: Send Bark notifications for task updates or tests when requested by the user or project instructions. Check whether the Bark key is set.
---

# Bark notifications

Follow the notification conditions and message format specified by the user or project. Send directly from the project root without hooks or background services.

Use the project root directory name as the title. Never forward conversations, commands, logs, credentials, or sensitive information.

- For a status check, run `if [ -n "${BARK_KEY:-}" ]; then echo "Set"; else echo "Unset"; fi` without sending a notification.
- Read the key only from `BARK_KEY`. If missing, ask the user to set it in the environment that launches Codex. Never read credential files or request or display the key in chat.

## Send a notification

Run the following command from the project root. Use a short test message for tests. For other events, replace the sample body with the status summary. Set `BARK_PROXY` to override the default proxy or set it to an empty string for a direct connection.

```bash
BARK_BODY='通知测试' uv run --no-project python - <<'PY'
import json, os, sys, urllib.request, urllib.error
from pathlib import Path

key = os.getenv("BARK_KEY", "")
if not key or any(c.isspace() for c in key):
    sys.exit("Set a valid BARK_KEY in the environment that launches Codex.")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

proxy = os.getenv("BARK_PROXY", "http://127.0.0.1:17890")
client = urllib.request.build_opener(
    urllib.request.ProxyHandler({"https": proxy} if proxy else {}), NoRedirect())
name = Path.cwd().name
data = dict(device_key=key, title=name, group="Codex/" + name, body=os.environ["BARK_BODY"][:10])
request = urllib.request.Request("https://api.day.app/push", json.dumps(data).encode(),
                                 {"Content-Type": "application/json"})
try:
    with client.open(request, timeout=8) as response:
        result = json.load(response)
except urllib.error.HTTPError as exc:
    sys.exit(f"Bark HTTP {exc.code}")
except (OSError, ValueError) as exc:
    sys.exit("Bark delivery status unknown. Error type: " + type(exc).__name__)
if not isinstance(result, dict) or result.get("code") != 200:
    sys.exit("Bark did not accept the notification.")
print("The Bark API accepted the notification.")
PY
```

Report API acceptance only when the request succeeds. Acceptance does not confirm delivery to the phone. If the request fails or times out, briefly report the status, avoid duplicate sends, and deliver the task results as usual.
