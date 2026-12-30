"""Run the extension DOM regression test when Node.js is available."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_zero_size_answer_and_hidden_content():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not on PATH")
    script = Path(__file__).with_suffix(".cjs")
    subprocess.run([node, str(script)], check=True, timeout=30)
