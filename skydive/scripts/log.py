"""One pending turn per local log. Only return a reply after its final marker."""

import argparse
import fcntl
import hashlib
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path

import dispatch
import lease

thread = os.environ.get("CODEX_THREAD_ID")
if not thread:
    raise SystemExit("Run inside Codex with CODEX_THREAD_ID set.")
key = hashlib.sha256(thread.encode()).hexdigest()
STATE = Path(tempfile.gettempdir()) / (".skydive-" + key)
ROOT = Path("/tmp")
os.umask(0o077)


def private(path, create=False):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise SystemExit("Pending request in this conversation. Use status.")
    except FileNotFoundError:
        raise SystemExit("No matching pending request.")
    meta = os.fstat(fd)
    if (
        not stat.S_ISREG(meta.st_mode)
        or meta.st_uid != os.getuid()
        or meta.st_nlink != 1
        or meta.st_mode & 0o077
    ):
        os.close(fd)
        raise SystemExit(f"Expected a private regular file at {path}")
    return os.fdopen(fd, "r+b", buffering=0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reply(data, turn):
    token, offset, checksum = turn.split()
    prefix = data[: int(offset)]
    if digest(prefix) != checksum:
        raise SystemExit("Request or history changed. Check the saved log.")
    lines = data[len(prefix) :].strip().splitlines()
    marker = ("COMPLETE " + token).encode()
    if len(lines) < 2 or lines[-1] != marker:
        return
    if any(line.startswith((b"COMPLETE ", b"CODEX ")) for line in lines[:-1]):
        raise SystemExit("Ambiguous reply. Check the saved log.")
    return b"\n".join(lines[:-1]).strip().decode()


def send(task):
    if not task.strip():
        raise SystemExit("Empty request.")
    owner = lease.Turn().owner
    with private(STATE, create=True) as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        try:
            for _ in range(20):
                token = str(10000000 + secrets.randbelow(90000000))
                folder = ROOT / ("skydive" + token)
                try:
                    folder.mkdir(mode=0o700)
                    break
                except FileExistsError:
                    continue
            else:
                raise SystemExit("Could not reserve a temporary folder.")
            block = (
                f"CODEX {token}\n"
                f"Open lease.txt in this folder NOW and reopen before every step and before saving. "
                f"Only proceed with fresh ACTIVE {token} and current time before its expiry. "
                "If stopped, expired, unreadable or uncertain, do no more work. "
                f"Append only STOPPED {token} on its own line and close. Never retry.\n"
                f"{task.strip()}\n"
                "Append a brief result here. If you need assistance, write HELP and your question here instead.\n"
                f"In either case end on a separate line with COMPLETE {token}\n"
                "SKYDIVE\n"
            ).encode()
            with private(folder / "request.txt", create=True) as f:
                f.write(block)
            (folder / "owner").write_text(owner)
            lease.publish(folder, "UNSENT " + token)
            (folder / "unsent").touch(mode=0o600)
            state.write(f"{token} {len(block)} {digest(block)}".encode())
        except BaseException:
            STATE.unlink()
            raise
    print(token)


def step(args):
    with private(STATE) as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        turn, _, consumed = state.read().decode().partition("\n")
        if (
            not turn
            or not STATE.exists()
            or not os.path.samestat(STATE.stat(), os.fstat(state.fileno()))
        ):
            raise SystemExit("No matching pending request.")
        token = turn.split()[0]
        if len(token) != 8 or not token.isdecimal():
            raise SystemExit("Invalid request ID.")
        if args.action == "status":
            print(token)
            return True
        if token != args.token:
            raise SystemExit("Wrong request for this conversation.")
        folder = ROOT / ("skydive" + token)
        meta = folder.lstat()
        if (
            not stat.S_ISDIR(meta.st_mode)
            or meta.st_uid != os.getuid()
            or meta.st_mode & 0o077
        ):
            raise SystemExit("Unsafe temporary directory.")
        log = folder / "request.txt"
        if args.action not in ("notify", "cancel") and (folder / "owner").exists():
            # A second supervisor, early wait or retire must never release live work.
            guard_lock = private(folder / "owner")
            try:
                fcntl.flock(guard_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if args.action == "wait":
                    return False
                raise SystemExit("Supervisor still active. Use cancel or wait.")
        if args.action == "cancel":
            if not (folder / "owner").exists():
                raise SystemExit("Legacy request. Verify idle before retiring.")
            if consumed or (folder / "lease.txt").read_text().startswith("DONE "):
                raise SystemExit("Already completed. Use wait and finish.")
            (folder / "cancel").touch()
            lease.publish(folder, "STOP " + token)
            try:
                (folder / "unsent").unlink()
            except FileNotFoundError:
                pass
            else:
                (folder / "never-sent").touch()
            print("Cancellation requested. Check queue before any other UI use.")
            return True
        with private(log) as f:
            data = f.read().replace(b"\r\n", b"\n")
        if consumed and consumed != digest(data):
            raise SystemExit("Completed reply was edited. Check the log.")
        cancelled = (folder / "cancel").exists()
        offset = int(turn.split()[1])
        stopped = (
            cancelled
            and digest(data[:offset]) == turn.split()[2]
            and data[offset:].strip() == ("STOPPED " + token).encode()
        )
        result = None if cancelled else reply(data, turn)
        if cancelled and args.action == "wait":
            if stopped or (folder / "never-sent").exists():
                dispatch.release(token)
                print(
                    "STOPPED " + token if stopped else "Never sent. Cancelled " + token
                )
                return True
            raise SystemExit("Cancelled. Verify idle before retiring. Do not resend.")
        if args.action == "retire":
            if result or consumed:
                raise SystemExit("Completed. Use wait and finish.")
            if not args.confirm_idle and not (
                stopped
                or (folder / "never-sent").exists()
                or (folder / "unsent").exists()
            ):
                raise SystemExit(
                    "Verify Skydive is idle and the task is obsolete first."
                )
            # Keep private evidence for uncertain delivery, without replaying it.
            archive = folder.with_name("retired-" + folder.name)
            folder.rename(archive)
            try:
                dispatch.release(token)
                STATE.unlink()
            except BaseException:
                archive.rename(folder)
                raise
            print("Retired without replay. Private archive:", archive)
            return True
        if args.action == "finish":
            if not consumed or not result:
                raise SystemExit("Read the complete reply with wait before finishing.")
            dispatch.release(token)
            for name in ("unsent", "owner", "lease.txt"):
                (folder / name).unlink(missing_ok=True)
            log.unlink()
            STATE.unlink()
            try:
                folder.rmdir()
            except OSError:
                print("Request deleted. Temporary directory could not be removed.")
            return True
        if args.action in ("notify", "_supervise"):
            if cancelled:
                raise SystemExit("Cancelled. Do not resend.")
            if result or consumed:
                raise SystemExit("Already answered. Use wait.")
            digits = " ".join(token)
            prompt = (
                f"Skydive, open slash T M P slash skydive {digits} slash request dot T X T "
                "in TextEdit. No spaces in the path. Follow the request, append your answer "
                "and completion line, save and close. No chat."
            )
            if args.action == "notify":
                fcntl.flock(state, fcntl.LOCK_UN)
                dispatch.notify(folder, token, args.timeout)
            else:
                if not (folder / "unsent").exists():
                    raise SystemExit("Already attempted. Do not resend.")

                def completed():
                    with private(log) as f:
                        content = f.read().replace(b"\r\n", b"\n")
                    if content[offset:].strip() == ("STOPPED " + token).encode():
                        raise lease.Cancelled("Skydive stopped")
                    return bool(reply(content, turn))

                fcntl.flock(state, fcntl.LOCK_UN)
                dispatch.supervise(folder, token, prompt, args.timeout, completed, turn)
            return True
        if result:
            if not consumed:
                state.write(("\n" + digest(data)).encode())
            dispatch.release(token)
            print(result)
            return True


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("send").add_argument("task")
    sub.add_parser("status")
    sub.add_parser("queue")
    sub.add_parser("claim-ui").add_argument("--timeout", type=float, default=180)
    sub.add_parser("release-ui")
    sub.add_parser("finish").add_argument("token")
    retire = sub.add_parser("retire")
    retire.add_argument("token")
    retire.add_argument("--confirm-idle", action="store_true")
    sub.add_parser("cancel").add_argument("token")
    supervisor = sub.add_parser("_supervise")
    supervisor.add_argument("token")
    supervisor.add_argument("--timeout", type=float, required=True)
    notify = sub.add_parser("notify")
    notify.add_argument("token")
    notify.add_argument("--timeout", type=float, default=180)
    wait = sub.add_parser("wait")
    wait.add_argument("token")
    wait.add_argument("--timeout", type=float, default=90)
    args = p.parse_args()
    if args.action == "claim-ui":
        dispatch.reserve("ui-" + key, args.timeout, voice=False)
        raise SystemExit(0)
    if args.action == "release-ui":
        dispatch.release("ui-" + key)
        raise SystemExit(0)
    if args.action == "queue":
        dispatch.status()
        raise SystemExit(0)
    if args.action == "send":
        send(args.task)
        raise SystemExit(0)
    deadline = time.monotonic() + getattr(args, "timeout", 0)
    while not step(args):
        if time.monotonic() >= deadline:
            raise SystemExit("Pending. Wait again with the same token.")
        time.sleep(0.5)
