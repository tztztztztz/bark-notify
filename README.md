# bark-notify

Use Bark to send brief task updates from Codex to your phone. Each notification uses the project root directory name as its title. You can request a notification at any time or configure automatic updates for a project.

## Quick start

1. Install `uv` and copy the entire `bark-notify` directory into your project's `.agents/skills/` directory.
2. Get your device key from the Bark app. Set `BARK_KEY` in the environment that launches Codex. Keep the key out of version control and chat messages.
3. Configure the proxy before starting Codex. The default is `http://127.0.0.1:17890`. For a direct connection, run `export BARK_PROXY=''`. To use another proxy, set `BARK_PROXY` to its URL.
4. Start Codex in the project root and ask `Use $bark-notify to check whether my device key is set.` This check sends no test message.
5. Ask `Use $bark-notify to send a test notification.` Check your phone to confirm delivery. If Bark accepts the request but the message never arrives, check your network connection and phone notification settings.

## Automatic notifications

Copy the following example into `AGENTS.md` at the project root. Adjust the time threshold, message language, and character limit as needed.

The example measures total task duration. A task that finishes in exactly 5 minutes triggers no completion notice. Codex sends an immediate notification whenever it needs user input to continue or encounters an unrecoverable failure.

```markdown
## Notifications

Use the `bark-notify` skill. Send notifications directly from the project root. Do not install, modify, or rely on hooks or run a background service.

- If the current task takes more than 5 minutes, verify the result and send a notification before the final response.
- If progress is blocked pending user input, send a notification before waiting, regardless of elapsed time.
- If the task fails and recovery is no longer possible, notify the user before reporting the failure, regardless of elapsed time.

Send only one notification per event, even if multiple conditions apply. Summarize the actual status in Chinese in at most 10 characters. If delivery fails or is uncertain, mention it in the response.
```
