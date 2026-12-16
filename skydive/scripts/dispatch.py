"""Serialize Voice turns across threads. Never expire a possibly delivered task."""

import hashlib
import os
import plistlib
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

import lease

BASE = Path.home() / "Library" / "Application Support" / "SkydiveSkill"


@contextmanager
def transaction():
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        BASE.is_symlink()
        or BASE.stat().st_uid != os.getuid()
        or BASE.stat().st_mode & 0o077
    ):
        raise SystemExit("Unsafe Skydive queue directory.")
    with closing(sqlite3.connect(BASE / "queue.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS turns (token TEXT UNIQUE, pid INTEGER, started INTEGER)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS revoked (token TEXT PRIMARY KEY, prefix TEXT, size INTEGER)"
        )
        yield db


def unlocked():
    data = subprocess.check_output(
        ["/usr/sbin/ioreg", "-a", "-n", "Root", "-d", "1"], timeout=5
    )
    info = plistlib.loads(data)
    return info.get("IOConsoleLocked") is False and any(
        s.get("kCGSSessionOnConsoleKey")
        and s.get("kCGSessionLoginDoneKey")
        and s.get("kCGSSessionUserIDKey") == os.getuid()
        and not s.get("CGSSessionScreenIsLocked")
        for s in info.get("IOConsoleUsers", [])
    )


def acknowledged(token, checksum, size):
    """Verify only the cancellation receipt. Never expose arbitrary replies."""
    folder = Path("/tmp") / ("skydive" + token)
    try:
        meta = folder.lstat()
        if (
            not stat.S_ISDIR(meta.st_mode)
            or meta.st_uid != os.getuid()
            or meta.st_mode & 0o077
        ):
            return False
        fd = os.open(
            folder / "request.txt", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        )
        with os.fdopen(fd, "rb") as f:
            meta = os.fstat(fd)
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != os.getuid()
                or meta.st_nlink != 1
                or meta.st_mode & 0o077
                or meta.st_size > size * 2 + 128
            ):
                return False
            data = f.read(size * 2 + 128).replace(b"\r\n", b"\n")
        return (
            hashlib.sha256(data[:size]).hexdigest() == checksum
            and data[size:].strip() == ("STOPPED " + token).encode()
        )
    except OSError:
        return False


def prune(db):
    for token, checksum, size in db.execute(
        "SELECT token,prefix,size FROM revoked"
    ).fetchall():
        if acknowledged(token, checksum, size):
            db.execute("DELETE FROM turns WHERE token=?", (token,))
            db.execute("DELETE FROM revoked WHERE token=?", (token,))

    for token, pid in db.execute(
        "SELECT token,pid FROM turns WHERE started IS NULL"
    ).fetchall():
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            db.execute("DELETE FROM turns WHERE token=?", (token,))


def status():
    with transaction() as db:
        prune(db)
        rows = db.execute("SELECT started,token FROM turns ORDER BY rowid").fetchall()
        active = rows and rows[0][0]
        if active:
            if db.execute(
                "SELECT 1 FROM revoked WHERE token=?", (rows[0][1],)
            ).fetchone():
                print("Cancelled. Awaiting STOPPED or verified idle.")
            print("Direct UI" if rows[0][1].startswith("ui-") else "Voice")
        print(
            f"Active for {int(time.time() - active)}s." if active else "Idle.",
            "Waiting:",
            len(rows) - int(bool(active)),
        )


def release(token):
    with transaction() as db:
        db.execute("DELETE FROM revoked WHERE token=?", (token,))
        db.execute("DELETE FROM turns WHERE token=?", (token,))


def reserve(token, timeout, voice=True, check=lambda: None):
    deadline = time.monotonic() + timeout
    with transaction() as db:
        prune(db)
        if db.execute("SELECT 1 FROM turns WHERE token=?", (token,)).fetchone():
            raise SystemExit("Reservation exists. Inspect queue before recovery.")
        db.execute("INSERT INTO turns VALUES (?, ?, NULL)", (token, os.getpid()))
    try:
        while True:
            check()
            with transaction() as db:
                prune(db)
                first = db.execute(
                    "SELECT token FROM turns ORDER BY rowid LIMIT 1"
                ).fetchone()
                if first == (token,):
                    if voice and not unlocked():
                        raise SystemExit(
                            "Desktop locked or unavailable. Unsent. Retry notify after unlocking."
                        )
                    check()
                    db.execute(
                        "UPDATE turns SET started=? WHERE token=?",
                        (int(time.time()), token),
                    )
                    break
            if time.monotonic() >= deadline:
                raise SystemExit(
                    "Queue busy. Unsent. Retry notify with the same token."
                )
            time.sleep(0.5)
    finally:
        with transaction() as db:
            db.execute("DELETE FROM turns WHERE token=? AND started IS NULL", (token,))


def notify(folder, token, timeout):
    if not (folder / "unsent").exists() or not (folder / "owner").exists():
        raise SystemExit(
            "Already attempted or legacy request. Use wait. Do not resend."
        )
    cmd = [
        sys.executable,
        str(Path(__file__).with_name("log.py")),
        "_supervise",
        token,
        "--timeout",
        str(timeout),
    ]
    # A separate session lets the supervisor revoke the lease and restore the mic
    # even if Codex kills the whole foreground process group.
    child = subprocess.Popen(cmd, stdin=subprocess.PIPE, start_new_session=True)
    try:
        while child.poll() is None:
            try:
                child.stdin.write(f"{time.time()}\n".encode())
                child.stdin.flush()
                child.wait(lease.INTERVAL)
            except subprocess.TimeoutExpired:
                continue
            except BrokenPipeError:
                break
    finally:
        child.stdin.close()
    if child.wait():
        raise SystemExit(child.returncode)


def supervise(folder, token, prompt, timeout, completed, turn):
    audio = None
    acquired = False
    dispatched = False
    try:
        guard = lease.Guard(folder, token)
        reserve(token, timeout, check=guard.check)
        acquired = True
        guard.check()
        (folder / "unsent").unlink()
        guard.check()
        guard.publish_active()
        dispatched = True
        audio = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("silent.py")), prompt],
            env=dict(os.environ, SKYDIVE_DISPATCH=token),
        )
        deadline = time.monotonic() + 600
        while True:
            if time.monotonic() > deadline:
                raise lease.Cancelled("no verified completion within ten minutes")
            guard.check()
            if audio.poll() is not None:
                if audio.returncode:
                    raise lease.Cancelled("uncertain voice delivery")
                if completed():
                    guard.check()
                    lease.publish(folder, "DONE " + token)
                    release(token)
                    return
            time.sleep(0.25)
    except BaseException as exc:
        if isinstance(exc, SystemExit) and str(exc).startswith(
            ("Queue busy.", "Desktop locked")
        ):
            lease.publish(folder, "UNSENT " + token)
            raise
        (folder / "cancel").touch()
        lease.publish(
            folder, "STOP " + token + " — cancelled. Do not perform any more actions."
        )
        (folder / "unsent").unlink(missing_ok=True)
        if audio is not None and audio.poll() is None:
            audio.terminate()
            audio.wait(timeout=8)
        if dispatched:
            _, size, checksum = turn.split()
            with transaction() as db:
                db.execute(
                    "INSERT OR REPLACE INTO revoked VALUES (?,?,?)",
                    (token, checksum, int(size)),
                )
                prune(db)
        if not dispatched:
            if acquired:
                release(token)
            (folder / "never-sent").touch()
        raise SystemExit(
            f"Cancelled {token} ({exc}). "
            + (
                "Delivery possible. Hold desktop until STOPPED or confirmed idle."
                if dispatched
                else "Never sent."
            )
        ) from exc
