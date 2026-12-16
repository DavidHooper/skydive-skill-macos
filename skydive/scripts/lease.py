"""A request belongs to a single live Codex turn, never the entire conversation."""

import json
import os
import select
import sys
import tempfile
import time
from pathlib import Path

INTERVAL = 5
TTL = 15


class Cancelled(Exception):
    pass


class Turn:
    """Read only lifecycle events in the originating local session. No chat is stored."""

    def __init__(self):
        thread = os.environ["CODEX_THREAD_ID"]
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        if not all(ch.isalnum() or ch == "-" for ch in thread):
            raise SystemExit("Invalid Codex thread identity. Unsent.")
        files = list((home / "sessions").glob("*/*/*/rollout-*-" + thread + ".jsonl"))
        if len(files) != 1:
            raise SystemExit("Cannot identify the local Codex turn. Unsent.")
        self.path = files[0]
        self.inode = self.path.stat().st_ino
        self.offset = 0
        self.current = None
        if not self.read():
            raise SystemExit("No live Codex turn. Unsent.")
        self.owner = self.current

    def read(self):
        with self.path.open("rb") as f:
            info = os.fstat(f.fileno())
            if info.st_ino != self.inode or info.st_size < self.offset:
                return None
            f.seek(self.offset)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                if not any(
                    tag in line
                    for tag in (b"task_started", b"turn_aborted", b"task_complete")
                ):
                    continue
                event = json.loads(line)
                if event.get("type") != "event_msg":
                    continue
                data = event["payload"]
                if data["type"] == "task_started":
                    self.current = data.get("turn_id")
                elif data["type"] in ("turn_aborted", "task_complete"):
                    self.current = None
        return self.current


def publish(folder, text):
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as out:
        out.write(text + "\n")
        tmp = Path(out.name)
    tmp.replace(folder / "lease.txt")


class Guard:
    """Parent sends heartbeats through stdin. The supervisor cannot renew itself."""

    def __init__(self, folder, token):
        self.folder, self.token = folder, token
        self.turn = Turn()
        self.active = False
        self.expires = 0
        self.check(initial=True)

    def check(self, initial=False):
        now = time.time()
        if (self.folder / "cancel").exists():
            raise Cancelled("explicit cancellation")
        if (
            self.turn.read() != self.turn.owner
            or (self.folder / "owner").read_text() != self.turn.owner
        ):
            raise Cancelled("Codex turn stopped or changed")
        if not initial and now >= self.expires:
            raise Cancelled("heartbeat expired")
        if select.select([sys.stdin], [], [], 1 if initial else 0)[0]:
            data = os.read(sys.stdin.fileno(), 4096)
            if not data:
                raise Cancelled("requesting process exited")
            for line in data.splitlines():
                self.expires = float(line) + TTL
            if self.expires <= now:
                raise Cancelled("stale heartbeat")
            if self.active:
                self.publish_active()
        if self.expires <= now:
            raise Cancelled("missing heartbeat")

    def publish_active(self):
        if (self.folder / "cancel").exists():
            raise Cancelled("explicit cancellation")
        self.active = True
        expiry = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(self.expires))
        publish(
            self.folder,
            f"ACTIVE {self.token} only until {expiry}. Reopen before each step.",
        )
