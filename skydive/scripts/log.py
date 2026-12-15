"""One pending turn per local log. Only return a reply after its final marker."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile
import time

thread = os.environ.get('CODEX_THREAD_ID')
if not thread:
    raise SystemExit('Run inside Codex with CODEX_THREAD_ID set.')
key = hashlib.sha256(thread.encode()).hexdigest()
STATE = Path(tempfile.gettempdir()) / ('.skydive-' + key)
ROOT = Path('/tmp')
os.umask(0o077)


def private(path, create=False):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise SystemExit('Pending request in this conversation. Use status.')
    except FileNotFoundError:
        raise SystemExit('No matching pending request.')
    meta = os.fstat(fd)
    if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
            or meta.st_nlink != 1 or meta.st_mode & 0o077):
        os.close(fd)
        raise SystemExit(f'Expected a private regular file at {path}')
    return os.fdopen(fd, 'r+b', buffering=0)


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


def send(task):
    if not task.strip():
        raise SystemExit('Empty request.')
    with private(STATE, create=True) as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        try:
            for _ in range(20):
                token = str(10000000 + secrets.randbelow(90000000))
                folder = ROOT / ('skydive' + token)
                try:
                    folder.mkdir(mode=0o700)
                    break
                except FileExistsError:
                    continue
            else:
                raise SystemExit('Could not reserve a temporary folder.')
            block = (f'CODEX {token}\n{task.strip()}\n'
                     'Append a brief result here. If you need assistance, write HELP and your question here instead.\n'
                     f'In either case end on a separate line with COMPLETE {token}\n'
                     'SKYDIVE\n').encode()
            with private(folder / 'request.txt', create=True) as f:
                f.write(block)
            state.write(f'{token} {len(block)} {digest(block)}'.encode())
        except BaseException:
            STATE.unlink()
            raise
    print(token)


def step(args):
    with private(STATE) as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        turn, _, consumed = state.read().decode().partition('\n')
        if not turn or not STATE.exists() or not os.path.samestat(STATE.stat(), os.fstat(state.fileno())):
            raise SystemExit('No matching pending request.')
        token = turn.split()[0]
        if len(token) != 8 or not token.isdecimal():
            raise SystemExit('Invalid request ID.')
        if args.action == 'status':
            print(token)
            return True
        if token != args.token:
            raise SystemExit('Wrong request for this conversation.')
        folder = ROOT / ('skydive' + token)
        meta = folder.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise SystemExit('Unsafe temporary directory.')
        log = folder / 'request.txt'
        with private(log) as f:
            data = f.read().replace(b'\r\n', b'\n')
        if consumed and consumed != digest(data):
            raise SystemExit('Completed reply was edited. Check the log.')
        result = reply(data, turn)
        if args.action == 'finish':
            if not consumed or not result:
                raise SystemExit('Read the complete reply with wait before finishing.')
            log.unlink()
            STATE.unlink()
            try:
                folder.rmdir()
            except OSError:
                print('Request deleted. Temporary directory could not be removed.')
            return True
        if args.action == 'notify':
            if result or consumed:
                raise SystemExit('Already answered. Use wait.')
            digits = ' '.join(token)
            prompt = (f'Skydive, open slash T M P slash skydive {digits} slash request dot T X T '
                      'in TextEdit. No spaces in the path. Follow the request, append your answer '
                      'and completion line, save and close. No chat.')
            subprocess.run([sys.executable, str(Path(__file__).with_name('silent.py')), prompt], check=True)
            return True
        if result:
            if not consumed:
                state.write(('\n' + digest(data)).encode())
            print(result)
            return True


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('send').add_argument('task')
    sub.add_parser('status')
    for name in ('notify', 'finish'):
        sub.add_parser(name).add_argument('token')
    wait = sub.add_parser('wait')
    wait.add_argument('token')
    wait.add_argument('--timeout', type=float, default=90)
    args = p.parse_args()
    if args.action == 'send':
        send(args.task)
        raise SystemExit(0)
    deadline = time.monotonic() + getattr(args, 'timeout', 0)
    while not step(args):
        if time.monotonic() >= deadline:
            raise SystemExit('Pending. Wait again with the same token.')
        time.sleep(0.5)
