import io
from types import SimpleNamespace
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import bark_notify as bark


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for item in (patch.object(bark, "STATE", self.root),
                     patch.object(bark, "RECEIPTS", self.root / "receipts"),
                     patch.dict(os.environ, {"BARK_KEY": "secret-test-value"}),
                     patch.object(bark.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)
        opener = patch.object(bark.urllib.request, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.cfg = {"name": "example", "group": "test"}

    def test_summary_payload(self):
        for event, text, expected in [
            ("stop", "CLIPasso 实验完成，测试通过", "草图已完成"),
            ("stop", "已修复 Bark 通知", "通知已修复"),
            ("stop", "模型训练未完成", "模型训练未完成"),
            ("stop", "项目收尾", "本轮用时8分钟"),
            ("approval", "uv add package", "依赖待授权"),
            ("question", "请选择输出格式", "请选择格式"),
            ("error", "pytest -q", "测试失败"),
        ]:
            args = SimpleNamespace(root=self.root, token="local", event=event)
            cfg = dict(self.cfg, enabled=True, token="local", events=[event])
            data = dict(cwd=str(self.root), hook_event_name=bark.EVENTS[event][0],
                        last_assistant_message=text + " secret-test-value",
                        tool_input={"command": text + " secret-test-value"},
                        tool_response={"exit_code": 1})
            with patch.object(bark, "read", return_value=cfg), patch.object(
                    bark, "turn_duration_ms", return_value=480000), patch.object(
                    bark.sys, "stdin", io.StringIO(json.dumps(data))):
                self.open.reset_mock()
                self.open.return_value = io.BytesIO(b'{"code":200}')
                bark.hook(args)
                body = json.loads(self.open.call_args[0][0].data)["body"]
                self.assertEqual(body, expected)
                self.assertLessEqual(len(body), 10)

    def test_stop_threshold(self):
        path = self.root / "events.jsonl"
        data = dict(cwd=str(self.root), hook_event_name="Stop", turn_id="current",
                    transcript_path=str(path))
        args = SimpleNamespace(root=self.root, token="local", event="stop")
        cfg = dict(self.cfg, enabled=True, events=["stop"], token="local")
        for elapsed, minutes, expected in [(299999, None, False), (300000, None, False),
                                           (300001, None, True), (300001, 10, False),
                                           (None, 5, False), (None, 0, True)]:
            if minutes is not None:
                cfg["min_minutes"] = minutes
            path.write_text("".join(json.dumps(dict(type="event_msg", payload=dict(
                type="task_complete", turn_id=turn, duration_ms=ms))) + "\n"
                for turn, ms in [("previous", 900000), ("current", elapsed)]))
            with patch.object(bark, "read", return_value=cfg), patch.object(
                    bark.sys, "stdin", io.StringIO(json.dumps(data))):
                self.open.reset_mock()
                data["session_id"] = str((elapsed, minutes))
                self.open.return_value = io.BytesIO(b'{"code":200}')
                bark.hook(args)
                self.assertEqual(self.open.called, expected, (elapsed, minutes))

    def test_active_turn(self):
        path = self.root / "events.jsonl"
        path.write_text(json.dumps(dict(type="event_msg", timestamp="2026-01-01T00:00:00Z",
                                       payload=dict(type="task_started", turn_id="current"))))
        with patch.object(bark.time, "time", return_value=1767225901):
            self.assertEqual(bark.turn_duration_ms(dict(turn_id="current", transcript_path=path)), 301000)

    def test_retry_and_deduplication(self):
        self.open.side_effect = [TimeoutError("secret-test-value"), io.BytesIO(b'{"code":200}')]
        for _ in range(2):
            bark.notify(self.cfg, "stop", "same-turn")
        self.assertEqual(self.open.call_count, 2)
        log = (self.root / "delivery.jsonl").read_text()
        self.assertNotIn("secret-test-value", log)
        self.assertEqual([json.loads(line)["status"] for line in log.splitlines()],
                         ["retry", "accepted", "duplicate"])

    def test_no_retry_for_rejection(self):
        self.open.side_effect = urllib.error.HTTPError("https://example.org", 403, "", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            bark.push(self.cfg, "stop")
        self.assertEqual(self.open.call_count, 1)

    def test_failure_allows_later_delivery(self):
        self.open.side_effect = [TimeoutError(), TimeoutError(), io.BytesIO(b'{"code":200}')]
        with self.assertRaises(TimeoutError):
            bark.notify(self.cfg, "stop", "turn")
        self.assertEqual(self.open.call_count, 2)
        bark.notify(self.cfg, "stop", "turn")
        self.assertEqual((bark.RECEIPTS / bark.digest("turn")).read_text(), "sent")


if __name__ == "__main__":
    unittest.main()
