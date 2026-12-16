import ctypes as c
import fcntl
import os
import signal
import subprocess
import sys
import time

import dispatch

ca = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
u = c.c_uint32


def addr(key):
    return (u * 3)(int.from_bytes(key.encode(), "big"), 0x676C6F62, 0)


def get(dev, key, count=1):
    data = (u * count)()
    size = u(c.sizeof(data))
    if ca.AudioObjectGetPropertyData(dev, addr(key), 0, None, c.byref(size), data):
        raise RuntimeError(key)
    return data[0] if count == 1 else data[: size.value // 4]


def select(dev):
    if ca.AudioObjectSetPropertyData(1, addr("dIn "), 0, None, 4, c.byref(u(dev))):
        raise RuntimeError("switch failed")
    time.sleep(0.6)
    if get(1, "dIn ") != dev:
        raise RuntimeError("switch not confirmed")


def name(dev):
    data = c.create_string_buffer(512)
    size = u(512)
    if ca.AudioObjectGetPropertyData(dev, addr("name"), 0, None, c.byref(size), data):
        raise RuntimeError("name")
    return data.value.decode()


devices = {name(d): d for d in get(1, "dev#", 128)}
print(devices)
if len(sys.argv) > 1:
    token = os.environ.get("SKYDIVE_DISPATCH")
    with dispatch.transaction() as db:
        if not db.execute(
            "SELECT 1 FROM turns WHERE token=? AND started IS NOT NULL", (token,)
        ).fetchone():
            raise SystemExit("Use log.py notify for serialized delivery.")
    mic_lock = (dispatch.BASE / "microphone.lock").open("a")
    fcntl.flock(mic_lock, fcntl.LOCK_EX)
original = get(1, "dIn ")
target = devices["BlackHole 2ch"]
print("input", name(original), "output", name(get(1, "dOut")))
if len(sys.argv) == 1:
    sys.exit()


def stop(*args):
    raise SystemExit(1)


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGHUP, stop)
try:
    select(target)
    time.sleep(3)
    print("running before speech", get(target, "gone"))
    subprocess.run(
        ["/usr/bin/say", "-a", str(target), "-r", "175", "--", sys.argv[1]],
        check=True,
        timeout=30,
    )
    print("sent")
    time.sleep(5)
finally:
    if get(1, "dIn ") == target:
        select(original)
    print("input now", name(get(1, "dIn ")))
