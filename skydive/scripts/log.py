"""One pending turn per local log. Only return a reply after its final marker."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import stat
import time

LOG = Path.home() / 'Skydive.txt'
STATE = Path.home() / '.skydive-turn'
os.umask(0o077)


def private(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    meta = os.fstat(fd)
    if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
            or meta.st_nlink != 1 or meta.st_mode & 0o077):
        os.close(fd)
        raise SystemExit(f'Expected a private regular file at {path}')
    return os.fdopen(fd, 'r+b', buffering=0)


def read_log():
    with private(LOG) as f:
        return f.read().replace(b'\r\n', b'\n')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reply(data, turn):
    token, offset, checksum = turn.split()
    prefix = data[:int(offset)]
    if digest(prefix) != checksum:
        raise SystemExit('Request or history changed. Check the saved log.')
    lines = data[len(prefix):].strip().splitlines()
    marker = ('COMPLETE ' + token).encode()
    if len(lines) < 2 or lines[-1] != marker:
        return
    if any(line.startswith((b'COMPLETE ', b'CODEX ')) for line in lines[:-1]):
        raise SystemExit('Ambiguous reply. Check the saved log.')
    return b'\n'.join(lines[:-1]).strip().decode()


def step(args):
    with private(STATE) as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        turn, _, consumed = state.read().decode().partition('\n')
        if args.action == 'send':
            data = read_log()
            if data and not turn:
                raise SystemExit('Existing untracked log. Refusing to append.')
            if turn and (consumed != digest(data) or not reply(data, turn)):
                raise SystemExit('Pending or changed reply. Run wait for ' + turn.split()[0])
            token = secrets.token_hex(4)
            block = (f'CODEX {token}\n{args.task.strip()}\n'
                     f'Append your answer below, then finish on a separate line with COMPLETE {token}\n'
                     'SKYDIVE\n').encode()
            with private(LOG) as f:
                f.seek(0, 2)
                f.write(block if not data else b'\n\n' + block)
            prefix = read_log()
            if not prefix.endswith(block):
                raise SystemExit('Concurrent edit. Check log.')
            state.seek(0)
            state.write(f'{token} {len(prefix)} {digest(prefix)}'.encode())
            state.truncate()
            print(token)
            return True
        if not turn or turn.split()[0] != args.token:
            raise SystemExit('No matching current turn.')
        data = read_log()
        if consumed and consumed != digest(data):
            raise SystemExit('Completed reply was edited. Check the log.')
        result = reply(data, turn)
        if result:
            if not consumed:
                state.write(('\n' + digest(data)).encode())
            print(result)
            return True


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('send').add_argument('task')
    wait = sub.add_parser('wait')
    wait.add_argument('token')
    wait.add_argument('--timeout', type=float, default=90)
    args = p.parse_args()
    deadline = time.monotonic() + getattr(args, 'timeout', 0)
    while not step(args):
        if time.monotonic() >= deadline:
            raise SystemExit('Pending. Wait again with the same token.')
        time.sleep(0.5)
