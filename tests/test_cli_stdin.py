"""Unit and subprocess tests for non-blocking stdin handling in bridge/cli.py."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge import cli  # noqa: E402


_CHILD_CODE = (
    "import json, sys, time; "
    f"sys.path.insert(0, {str(ROOT)!r}); "
    "from bridge import cli; "
    "t0 = time.monotonic(); "
    "res = cli._read_piped_stdin(sys.argv[1], pipe_probe_timeout_s=float(sys.argv[2])); "
    "dt = time.monotonic() - t0; "
    "print(json.dumps({'is_tty': res[0], 'text': res[1], 'elapsed': dt}))"
)


def test_idle_open_pipe_does_not_hang():
    proc = subprocess.Popen(
        [sys.executable, "-c", _CHILD_CODE, "hello", "0.15"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # Intentionally keep proc.stdin OPEN with zero bytes written.
        rc = proc.wait(timeout=3.0)
        out = proc.stdout.read() if proc.stdout else ""
        err = proc.stderr.read() if proc.stderr else ""
    finally:
        if proc.stdin:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)
    assert rc == 0, err
    import json

    data = json.loads(out.strip())
    assert data["is_tty"] is False
    assert data["text"] == ""
    assert data["elapsed"] < 2.0


def test_pipe_with_data_is_read():
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_CODE, "hello", "0.5"],
        input="piped body",
        capture_output=True,
        text=True,
        timeout=3.0,
        check=True,
    )
    import json

    data = json.loads(proc.stdout.strip())
    assert data["is_tty"] is False
    assert data["text"] == "piped body"


def test_regular_file_stdin_is_read(tmp_path: Path):
    f = tmp_path / "sample.txt"
    f.write_text("file body line 1\nfile body line 2", encoding="utf-8")
    with f.open("r", encoding="utf-8") as fh:
        proc = subprocess.run(
            [sys.executable, "-c", _CHILD_CODE, "hello", "0.1"],
            stdin=fh,
            capture_output=True,
            text=True,
            timeout=3.0,
            check=True,
        )
    import json

    data = json.loads(proc.stdout.strip())
    assert data["is_tty"] is False
    assert data["text"] == "file body line 1\nfile body line 2"


def test_dash_prompt_reads_full_pipe():
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_CODE, "-", "0.1"],
        input="full dash input",
        capture_output=True,
        text=True,
        timeout=3.0,
        check=True,
    )
    assert time.monotonic() - t0 < 2.5
    import json

    data = json.loads(proc.stdout.strip())
    assert data["is_tty"] is False
    assert data["text"] == "full dash input"
