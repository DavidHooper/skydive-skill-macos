"""Isolated CLI tests. Replace Voice and the desktop check before dispatch."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


class DispatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        shutil.copytree("skydive/scripts", self.home / "scripts")
        (self.home / "scripts/silent.py").write_text("""
from pathlib import Path
import os
with (Path.home()/'events').open('a') as f:
    f.write(os.environ['CODEX_THREAD_ID']+'\\n')
""")
        with (self.home / "scripts/dispatch.py").open("a") as f:
            f.write("\ndef unlocked(): return not (Path.home()/'locked').exists()\n")
        self.sessions = self.home / "sessions/2026/12/16"
        self.sessions.mkdir(parents=True)
        for name in "abc":
            (self.sessions / f"rollout-test-{name}.jsonl").write_text(
                '{"type":"event_msg","payload":{"type":"task_started","turn_id":"test"}}\n'
            )
        self.events = self.home / "events"

    def start(self, thread, *args):
        p = subprocess.Popen(
            [sys.executable, str(self.home / "scripts/log.py"), *args],
            env=dict(
                os.environ,
                HOME=str(self.home),
                CODEX_HOME=str(self.home),
                TMPDIR=str(self.home),
                CODEX_THREAD_ID=thread,
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, p)
        return p

    def stop(self, p):
        if p.poll() is None:
            p.kill()
        p.communicate()

    def check(self, thread, *args, error=None):
        p = self.start(thread, *args)
        out, err = p.communicate(timeout=5)
        if error:
            self.assertNotEqual(p.returncode, 0)
            self.assertIn(error, err)
        else:
            self.assertEqual(p.returncode, 0, err)
        return out.strip()

    def send(self, thread):
        token = self.check(thread, "send", "simulated")
        folder = Path("/tmp") / ("skydive" + token)
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(shutil.rmtree, folder.with_name("retired-" + folder.name), True)
        return token

    def answer(self, thread, token):
        with (Path("/tmp") / ("skydive" + token) / "request.txt").open("a") as f:
            f.write("done\nCOMPLETE " + token + "\n")
        self.assertEqual(self.check(thread, "wait", token), "done")
        self.check(thread, "finish", token)

    def until(self, predicate, seconds=5):
        end = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() > end:
                self.fail("Timed out waiting for test condition")
            time.sleep(0.05)

    def active(self, thread, token):
        p = self.start(thread, "notify", token)
        self.until(lambda: self.events.exists() and thread in self.events.read_text())
        return p

    def folder(self, token):
        return Path("/tmp") / ("skydive" + token)

    def abort(self, thread):
        with (self.sessions / f"rollout-test-{thread}.jsonl").open("a") as f:
            f.write(
                '{"type":"event_msg","payload":{"type":"turn_aborted","reason":"interrupted"}}\n'
            )

    def test_serial(self):
        a, b, c = [self.send(t) for t in "abc"]
        first = self.active("a", a)
        self.check("a", "notify", a, error="Already attempted")
        self.check("a", "wait", a, "--timeout", "0", error="Pending")
        self.check("b", "notify", b, "--timeout", "0", error="Queue busy")
        jobs = []
        for n, (t, k) in enumerate([("b", b), ("c", c)], 1):
            jobs.append(self.start(t, "notify", k))
            self.until(lambda n=n: "Waiting: " + str(n) in self.check("a", "queue"))
            self.assertIn("UNSENT", (self.folder(k) / "lease.txt").read_text())
        self.assertEqual(self.events.read_text(), "a\n")
        self.answer("a", a)
        self.assertEqual(first.wait(4), 0)
        self.until(lambda: self.events.read_text() == "a\nb\n")
        self.answer("b", b)
        self.until(lambda: self.events.read_text() == "a\nb\nc\n")
        self.answer("c", c)
        for job in jobs:
            self.assertEqual(job.wait(4), 0)
        self.assertIn("Idle", self.check("c", "queue"))

    def test_queue_stop(self):
        a = self.send("a")
        self.check("b", "claim-ui")
        self.check("c", "release-ui")
        p = self.start("a", "notify", a)
        self.until(lambda: "Waiting: 1" in self.check("b", "queue"))
        self.abort("a")
        self.assertNotEqual(p.wait(4), 0)
        self.check("b", "release-ui")
        self.assertIn("Never sent", self.check("a", "wait", a))
        self.assertFalse(self.events.exists())
        self.check("a", "notify", a, error="Cancelled")
        self.check("a", "retire", a)
        self.assertIn("Idle", self.check("b", "queue"))

    def test_active_stop(self):
        a = self.send("a")
        p = self.active("a", a)
        self.check("b", "claim-ui", "--timeout", "0", error="Queue busy")
        self.abort("a")
        self.assertNotEqual(p.wait(4), 0)
        self.assertIn("STOP " + a, (self.folder(a) / "lease.txt").read_text())
        self.check("a", "wait", a, error="Cancelled")
        self.check("a", "retire", a, error="Verify")
        self.check("b", "retire", a, "--confirm-idle", error="No matching")
        self.check("b", "claim-ui", "--timeout", "0", error="Queue busy")
        log = self.folder(a) / "request.txt"
        before = log.read_text()
        log.write_text(before + "late\nCOMPLETE " + a + "\n")
        self.check("a", "wait", a, error="Cancelled")
        log.write_text(before + "STOPPED " + a + "\n")
        self.assertIn("Idle", self.check("b", "queue"))
        self.assertEqual(self.check("a", "wait", a), "STOPPED " + a)
        self.assertIn("Idle", self.check("b", "queue"))
        self.check("a", "retire", a)

    def test_killed_parent(self):
        a = self.send("a")
        lock = self.home / "locked"
        lock.touch()
        self.check("a", "notify", a, error="locked")
        self.assertFalse(self.events.exists())
        lock.unlink()
        p = self.active("a", a)
        p.kill()
        p.wait()
        self.until(lambda: "STOP " in (self.folder(a) / "lease.txt").read_text())
        self.check("a", "retire", a, "--confirm-idle")
        self.assertIn("Idle", self.check("b", "queue"))

    def test_heartbeat_expiry(self):
        import signal

        a = self.send("a")
        p = self.active("a", a)
        lease = self.folder(a) / "lease.txt"
        initial = lease.read_text()
        self.until(lambda: lease.read_text() != initial, 7)
        self.assertTrue(lease.read_text().startswith("ACTIVE "))
        p.send_signal(signal.SIGSTOP)
        try:
            start = time.monotonic()
            self.until(lambda: lease.read_text().startswith("STOP "), 17)
            self.assertAlmostEqual(time.monotonic() - start, 15, delta=1.5)
        finally:
            p.send_signal(signal.SIGCONT)
        self.assertNotEqual(p.wait(6), 0)
        self.assertIn("Awaiting STOPPED", self.check("b", "queue"))
        self.check("a", "retire", a, "--confirm-idle")

    def test_new_turn_cannot_revive_old_request(self):
        token = self.send("a")
        self.abort("a")
        with (self.sessions / "rollout-test-a.jsonl").open("a") as f:
            f.write(
                '{"type":"event_msg","payload":{"type":"task_started","turn_id":"new"}}\n'
            )
        self.check("a", "notify", token, error="Never sent")
        self.assertFalse(self.events.exists())
        self.check("a", "retire", token)

    def test_explicit_cancel(self):
        token = self.send("a")
        p = self.active("a", token)
        self.check("a", "cancel", token)
        self.assertNotEqual(p.wait(4), 0)
        self.check("a", "retire", token, error="Verify")
        self.check("a", "retire", token, "--confirm-idle")
