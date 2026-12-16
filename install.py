"""Install only the reviewed skill files, without replacing local edits."""

import os
import tempfile
from pathlib import Path

source = Path(__file__).resolve().parent / "skydive"
root = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser() / "skills"
dest = root / "skydive"
files = (
    "SKILL.md",
    "agents/openai.yaml",
    "scripts/silent.py",
    "scripts/log.py",
    "scripts/dispatch.py",
    "scripts/lease.py",
)

root.mkdir(parents=True, exist_ok=True)
if dest.exists() or dest.is_symlink():
    if not dest.is_symlink() and all(
        (dest / f).is_file() and (dest / f).read_bytes() == (source / f).read_bytes()
        for f in files
    ):
        print(f"Already installed at {dest}")
        raise SystemExit(0)
    raise SystemExit(f"Refusing to replace {dest}. Move it to a backup first.")

with tempfile.TemporaryDirectory(dir=root) as tmp:
    stage = Path(tmp) / "skydive"
    for f in files:
        target = stage / f
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / f).read_bytes())
    stage.rename(dest)
print(f"Installed at {dest}")
