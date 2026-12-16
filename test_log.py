import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LogTest(unittest.TestCase):
    def test_protocol(self):
        with tempfile.TemporaryDirectory() as home:
            sessions = Path(home) / "sessions/2026/12/16"
            sessions.mkdir(parents=True)
            for name in ("first", "second"):
                (sessions / f"rollout-test-{name}.jsonl").write_text(
                    '{"type":"event_msg","payload":{"type":"task_started","turn_id":"test"}}\n'
                )

            def run(*args, ok=True, thread="first"):
                r = subprocess.run(
                    [sys.executable, "skydive/scripts/log.py", *args],
                    env=dict(
                        os.environ,
                        HOME=home,
                        TMPDIR=home,
                        CODEX_HOME=home,
                        CODEX_THREAD_ID=thread,
                    ),
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(r.returncode == 0, ok, r.stderr)
                if not ok:
                    self.assertEqual(r.stdout, "")
                return r.stdout.strip()

            token = run("send", "check")

            def path(t):
                return Path("/tmp") / ("skydive" + t) / "request.txt"

            log = path(token)
            other = run("send", "second", thread="second")
            self.assertNotEqual(token, other)
            self.assertEqual(run("status"), token)
            self.assertEqual(run("status", thread="second"), other)
            run("finish", token, thread="second", ok=False)
            run("send", "no identity", thread="", ok=False)
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            original = log.read_bytes()
            args = ("wait", token, "--timeout", "0")
            for suffix in [
                "",
                "partial",
                "answer\nCOMPLETE other",
                "COMPLETE " + token,
                "answer\nCOMPLETE " + token + "\nmore",
            ]:
                log.write_bytes(original + suffix.encode())
                run(*args, ok=False)
                run("send", "other", ok=False)
            log.write_bytes(original + f"one\ntwo\nCOMPLETE {token}\n".encode())
            run("send", "unread", ok=False)
            self.assertEqual(run(*args), "one\ntwo")
            run("send", "still processing", ok=False)
            run("finish", token, thread="second", ok=False)
            saved = log.read_bytes()
            log.write_bytes(saved + b"changed")
            run("finish", token, ok=False)
            log.write_bytes(saved)
            run("finish", token)
            self.assertFalse(log.parent.exists())
            self.assertTrue(path(other).exists())
            run(*args, ok=False)
            with path(other).open("a") as out:
                out.write(f"answer\nCOMPLETE {other}\n")
            run("finish", other, thread="second", ok=False)
            self.assertEqual(run("wait", other, thread="second"), "answer")
            run("finish", other, thread="second")
            self.assertFalse(path(other).parent.exists())
            self.assertFalse(list(Path(home).glob(".skydive-*")))
            new = run("send", "again")
            run(*args, ok=False)
            run("wait", new, "--timeout", "0", ok=False)
            with path(new).open("a") as out:
                out.write(f"HELP Which channel?\nCOMPLETE {new}\n")
            self.assertEqual(run("wait", new), "HELP Which channel?")
            run("finish", new)


if __name__ == "__main__":
    unittest.main()
