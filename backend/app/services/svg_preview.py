"""Rasterize an already authorized SVG. Never serve its original markup as a fallback."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from fastapi import HTTPException

_SCRIPT = Path(__file__).with_suffix(".cjs")
_SLOTS = threading.BoundedSemaphore(2)
_LIMIT = 2 * 1024**2
_TIMEOUT = 15
_UNAVAILABLE = "流程图预览暂不可用"


def render(data: bytes) -> bytes:
    if (not data or len(data) > _LIMIT or b"\0" in data or b"<!ENTITY" in data
            or not re.search(rb"<svg(?=[\s/>])", data[:8192])):
        raise HTTPException(404, "无法预览此流程图")
    node = shutil.which("node", path=os.environ.get("PATH", "") + ":/usr/local/bin:/opt/homebrew/bin")
    if not node or not (_SCRIPT.parents[2] / "node_modules/playwright").is_dir() or not _SLOTS.acquire(False):
        raise HTTPException(503, _UNAVAILABLE)

    try:
        # No credentials in the child environment, URL, command line, logs or files.
        env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER") if k in os.environ}
        with subprocess.Popen([node, str(_SCRIPT)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=True) as proc:
            try:
                png, _ = proc.communicate(data, timeout=_TIMEOUT)
            except subprocess.TimeoutExpired:
                # Give Playwright's signal handler time to tear down Chrome and its private profile.
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise HTTPException(503, _UNAVAILABLE) from None
            if proc.returncode == 4:
                raise HTTPException(404, "无法预览此流程图")
            if proc.returncode or not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise HTTPException(503, _UNAVAILABLE)
            return png
    except OSError:
        raise HTTPException(503, _UNAVAILABLE) from None
    finally:
        _SLOTS.release()
