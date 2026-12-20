"""Use only the requesting local user's dedicated Chrome profile for Yuque pages."""
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import threading

from ..config import settings

_SCRIPT = Path(__file__).with_name("yuque_reader.cjs")
_lock = threading.Lock()
_sessions = {}


def profile(user):
    return Path(settings.DATA_DIR) / "yuque-profiles" / hashlib.sha256(user.encode()).hexdigest()


def enabled(user):
    return (profile(user) / "dedicated-enabled").is_file()


def _start(user, url=None):
    from .external_docs import SourceError

    node = shutil.which("node", path=os.environ.get("PATH", "") + ":/usr/local/bin:/opt/homebrew/bin")
    if not node or not (_SCRIPT.parents[2] / "node_modules/playwright").is_dir():
        raise SourceError("语雀浏览器组件未安装，请在 backend 目录执行 npm install")
    folder = profile(user)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    args = [node, str(_SCRIPT), str(folder)]
    if url:
        args.append(url)
    # Do not pass application credentials to the browser process.
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER") if k in os.environ}
    return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)


def _busy(user):
    process = _sessions.get(user)
    if process and process.poll() is None:
        return True
    _sessions.pop(user, None)
    return False


def login(user):
    from .external_docs import SourceError

    with _lock:
        if _busy(user):
            raise SourceError("请先关闭正在使用的语雀专用窗口，再重试")
        process = _start(user)
        _sessions[user] = process
    ready, _, _ = select.select([process.stdout], [], [], 40)
    if not ready or process.stdout.readline().strip() != b"ready":
        if process.poll() is None:
            process.terminate()
        raise SourceError("无法打开语雀登录页，请检查本机 Chrome 和网络")

    (profile(user) / "dedicated-enabled").touch(mode=0o600)


def read(user, url):
    from .external_docs import SourceError

    with _lock:
        if _busy(user):
            raise SourceError("请在专用窗口登录语雀并关闭该窗口，再重新读取")
        process = _start(user, url)
        _sessions[user] = process
    try:
        output, _ = process.communicate(timeout=55)
        result = json.loads(output)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise SourceError("语雀页面加载超时，请稍后重试") from None
    except ValueError:
        raise SourceError("无法启动语雀浏览器，请检查 Chrome 安装和登录窗口") from None
    if result.get("error"):
        raise SourceError(result["error"])
    if not result.get("text", "").strip():
        raise SourceError("语雀正文为空，图片文档请补充截图")
    return result
