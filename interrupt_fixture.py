"""Integration fixture. Run with queued or active. Uses a loopback stub, never Voice."""

import http.server
import json
import os
import pathlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(
            b'event: response.created\ndata: {"type":"response.created","response":{"id":"resp_1","status":"in_progress"}}\n\n'
        )
        self.wfile.flush()
        hold.wait(180)


hold = threading.Event()
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as t:
    d = pathlib.Path(t)
    (d / "config.toml").write_text(f"""model_provider = "fixture"
model = "gpt-5"
[model_providers.fixture]
name = "fixture"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
""")
    env = {
        k: v for k, v in os.environ.items() if k in ["PATH", "LANG", "USER", "TMPDIR"]
    }
    env.update(CODEX_HOME=t, HOME=t)
    with (d / "err").open("w") as errfile:
        p = subprocess.Popen(
            ["codex", "app-server", "--stdio"],
            env=env,
            cwd=t,
            stdin=-1,
            stdout=-1,
            stderr=errfile,
            text=True,
        )
    msgs = queue.Queue()

    def read():
        for line in p.stdout:
            msgs.put(json.loads(line))
        msgs.put(None)

    threading.Thread(target=read, daemon=True).start()

    def call(i, name, **params):
        print("call", name, flush=True)
        p.stdin.write(json.dumps({"id": i, "method": name, "params": params}) + "\n")
        p.stdin.flush()
        while True:
            r = msgs.get(timeout=15)
            if r is None:
                raise RuntimeError((d / "err").read_text()[-500:])
            if r.get("id") == i:
                if "error" in r:
                    raise RuntimeError(r["error"])
                return r["result"]

    def show():
        for f in d.glob("sessions/*/*/*/*.jsonl"):
            print(
                "rollout",
                [
                    (v["payload"]["type"], v["payload"].get("reason"))
                    for v in map(json.loads, f.open())
                    if v["type"] == "event_msg"
                ],
                flush=True,
            )

    try:
        call(1, "initialize", clientInfo={"name": "skydive_test", "version": "1"})
        thread = call(2, "thread/start", cwd=t, modelProvider="fixture")["thread"]["id"]
        turn = call(
            3,
            "turn/start",
            threadId=thread,
            input=[{"type": "text", "text": "local cancellation fixture"}],
        )["turn"]["id"]
        time.sleep(1)
        show()
        scripts = d / "scripts"
        shutil.copytree(pathlib.Path.cwd() / "skydive/scripts", scripts)
        with (scripts / "dispatch.py").open("a") as file:
            file.write("\ndef unlocked(): return True\n")
        (scripts / "silent.py").write_text(
            'from pathlib import Path\n(Path.home()/"sent").touch()'
        )
        env.update(CODEX_THREAD_ID=thread, TMPDIR=t)

        def log(*args, asynchronous=False):
            proc = subprocess.Popen(
                [sys.executable, str(scripts / "log.py"), *args],
                env=env,
                stdout=-1,
                stderr=-1,
                text=True,
            )
            if asynchronous:
                return proc
            result, err = proc.communicate(timeout=5)
            if proc.returncode:
                raise RuntimeError(err)
            return result.strip()

        queued = sys.argv[1] == "queued"
        if queued:
            log("claim-ui")
        token = log("send", "inert test")
        folder = pathlib.Path("/tmp") / ("skydive" + token)
        job = log("notify", token, asynchronous=True)
        start = time.monotonic()
        while not ("Waiting: 1" in log("queue") if queued else (d / "sent").exists()):
            if time.monotonic() - start > 5:
                raise RuntimeError("No reservation")
            time.sleep(0.05)
        print(log("queue"))
        start = time.monotonic()
        call(4, "turn/interrupt", threadId=thread, turnId=turn)
        _, err = job.communicate(timeout=6)
        print("cancelled in", round(time.monotonic() - start, 2), "s", err.strip())
        show()
        assert job.returncode and (folder / "lease.txt").read_text().startswith("STOP ")
        if queued:
            log("release-ui")
            assert not (d / "sent").exists() and "Never sent" in log("wait", token)
        else:
            assert "Active" in log("queue")
            with (folder / "request.txt").open("a") as f:
                f.write("STOPPED " + token + "\n")
            assert log("wait", token) == "STOPPED " + token
        assert "Idle" in log("queue")
        print("PASS", sys.argv[1])
        log("retire", token)
        shutil.rmtree(folder.with_name("retired-" + folder.name))
    finally:
        hold.set()
        p.terminate()
        p.wait(5)
        time.sleep(1)
