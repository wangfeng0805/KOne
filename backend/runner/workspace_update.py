"""Verified user-initiated desktop updates. Only the installed program is replaced."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

VERSION = "0.3.0"
PUBLIC = bytes.fromhex("1b75488df854768f5dc51c46a9110706f41861288039946e94546272eb70a139")
if __package__:
    from .desktop_release import INSTALLERS
else:
    from desktop_release import INSTALLERS

SYSTEMS = tuple(INSTALLERS)
MAX_BYTES = 160 * 1024 * 1024
PREFIX = ".kasi-update-"


def version(label):
    if not isinstance(label, str) or not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", label, re.ASCII):
        raise ValueError("助手版本无效")
    return tuple(map(int, label.split(".")))


def metadata(system, label, size, digest):
    version(label)
    if (system not in SYSTEMS or type(size) is not int or not 0 < size <= MAX_BYTES
            or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)):
        raise ValueError("更新信息无效")
    return dict(product="KasiOne", system=system, version=label, size=size, sha256=digest)


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")


def sign(data, key):
    return canonical({**data, "signature": key.sign(canonical(data)).signature.hex()})


def verify(raw, system, installed=VERSION):
    try:
        if len(raw) > 4096:
            raise ValueError()
        obj = json.loads(raw)
        sig = bytes.fromhex(obj.pop("signature"))
        VerifyKey(PUBLIC).verify(canonical(obj), sig)
        if obj != metadata(system, obj["version"], obj["size"], obj["sha256"]):
            raise ValueError()
        return obj if version(obj["version"]) > version(installed) else None
    except (ValueError, TypeError, AttributeError, KeyError, BadSignatureError) as exc:
        raise ValueError("更新签名或系统版本不匹配") from exc


def receive(stream, path, data):
    digest = hashlib.sha256()
    remaining = data["size"]
    with path.open("xb") as out:
        try:
            while remaining:
                part = stream.read(min(262144, remaining))
                if not part:
                    raise ValueError("下载未完成")
                remaining -= len(part)
                digest.update(part)
                out.write(part)
            if stream.read(1) or not hmac.compare_digest(digest.hexdigest(), data["sha256"]):
                raise ValueError("安装包校验失败")
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise


def installed_path():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "KasiOne" / "KasiOne.exe"
    if sys.platform == "darwin":
        return Path.home() / "Applications" / "KasiOne.app"
    raise ValueError("仅支持 Windows 和 Mac")


def executable(app):
    return app/"Contents/MacOS/KasiOne" if app.suffix == ".app" else app


def launch(app, *args):
    return subprocess.Popen([str(executable(app)), *args], cwd=app.parent,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT":"1"})


def replace_and_start(target, staged, start, timeout=35):
    """Run in a separate copy. Wait for the Windows bootloader to release its EXE."""
    backup = staged.parent / ("previous" + target.suffix)
    end = time.monotonic() + timeout
    while True:
        try:
            target.rename(backup)
            break
        except PermissionError:
            if time.monotonic() >= end:
                start(target, False)
                return False
            time.sleep(.25)
    try:
        staged.rename(target)
        if start(target, True):
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    # Never delete the previous program if a new process still has the target locked.
    if target.exists():
        target.rename(staged)
    backup.rename(target)
    start(target, False)
    return False


def unpack(package, app):
    if app.suffix != ".app":
        shutil.copy2(package, app)
        return
    mount = app.parent/"image"
    mount.mkdir()
    subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
                    "-mountpoint", mount, package], check=True, timeout=75)
    try:
        subprocess.run(["/usr/bin/ditto", mount/"KasiOne.app", app], check=True, timeout=90)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app],
                       check=True, timeout=60)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", mount], check=True, timeout=45)


def wait_file(path, seconds, proc=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.is_file():
            return True
        if proc and proc.poll() is not None:
            break
        time.sleep(.2)
    return False


def transaction(name):
    if not re.fullmatch(r"\.kasi-update-[a-z0-9_]{8,32}", name):
        raise ValueError("更新位置无效")
    work = installed_path().parent / name
    if work.is_symlink() or not work.is_dir():
        raise ValueError("更新目录已失效")
    return work


def cleanup():
    """Remove only completed transactions after the worker has had time to exit."""
    parent = installed_path().parent
    for path in parent.glob(PREFIX + "*"):
        try:
            work = transaction(path.name)
            if (work/"finished").stat().st_mtime < time.time() - 86400 and not (work/"image").is_mount():
                shutil.rmtree(work)
        except (OSError, ValueError):
            continue


def apply_update(mode):
    """Executed by the verified candidate, never by the installed copy."""
    target = installed_path()
    exe = Path(sys.executable).resolve()
    source = exe.parents[2] if sys.platform == "darwin" else exe
    work = transaction(source.parent.name)
    if source != (work/target.name).resolve() or source.parent != work.resolve():
        raise ValueError("请使用工作台提供的更新入口")
    staged = work / ("candidate" + target.suffix)
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/ditto", source, staged], check=True, timeout=90)
    else:
        shutil.copy2(source, staged)
    (work/"waiting").touch(exist_ok=False)
    if not wait_file(work/"release", 120):
        return None

    def start(app, check):
        if not check:
            launch(app, "--background", mode)
            return True
        child = launch(app, "--background", mode, "--receipt", work.name)
        if wait_file(work/"ready", 75, child):
            return True
        (work/"cancel").touch()
        child.wait(timeout=25)
        return False

    success = replace_and_start(target, staged, start)
    (work/"finished").touch()
    return success


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Updater:
    def __init__(self, origin, mode, notify):
        self.origin, self.mode, self.notify = origin, mode, notify
        if sys.platform == "darwin" and platform.machine() != "arm64":
            raise ValueError("Mac 仅支持 Apple M 系列芯片")
        self.system = "mac-arm64" if sys.platform == "darwin" else "windows"
        self.lock = threading.Lock()
        self.active = 0
        self.available = None
        self.state = "checking"
        self.work = None
        self.probe = threading.Event()

    def snapshot(self):
        with self.lock:
            return dict(version=VERSION, platform=self.system, state=self.state,
                        latest=self.available["version"] if self.available else "")

    @contextmanager
    def operation(self):
        with self.lock:
            if self.state in ("downloading","restarting"):
                raise ValueError("助手正在更新，请稍后重试")
            self.active += 1
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1

    def fetch(self, kind):
        # No server-provided URLs, cross-host redirects, auth headers or browser cookies.
        url = f"{self.origin}/api/workspace-device/{kind}/{self.system}"
        return build_opener(ProxyHandler({}), NoRedirect()).open(
            Request(url, headers={"Cache-Control":"no-cache"}), timeout=25)

    def check(self):
        try:
            with self.fetch("updates") as stream:
                entry = verify(stream.read(4097), self.system)
            state = "available" if entry else "current"
        except Exception:
            entry, state = None, "unavailable"
        with self.lock:
            if self.state in ("downloading","restarting"):
                return
            self.available, self.state = entry, state
        if entry:
            self.notify("available", entry["version"])

    def poll(self):
        while True:
            self.probe.clear()
            self.check()
            self.probe.wait(900 if self.state == "unavailable" else 21600)

    def start(self, label):
        with self.lock:
            if (self.active or not self.available or self.state not in ("available","failed")
                    or self.available["version"] != label):
                return False
            self.state = "downloading"
            threading.Thread(target=self._download, args=(self.available,), daemon=True).start()
            return True

    def _download(self, data):
        try:
            self.stage(data)
        except Exception:
            with self.lock:
                self.state = "failed"
            self.notify("failed", data["version"])

    def stage(self, data):
        target = installed_path()
        if Path(sys.executable).resolve() != executable(target).resolve() or target.is_symlink():
            raise ValueError("请从安装位置启动")
        work = Path(tempfile.mkdtemp(prefix=PREFIX, dir=target.parent))
        try:
            package = work / ("download.dmg" if target.suffix == ".app" else "download.exe")
            with self.fetch("installers") as stream:
                receive(stream, package, data)
            candidate = work/target.name
            unpack(package, candidate)
            package.unlink()
            if launch(candidate, "--self-test", data["version"]).wait(timeout=100) != 0:
                raise ValueError("新版自检失败")
            worker = launch(candidate, "--apply-update", self.mode)
            if not wait_file(work/"waiting", 105, worker):
                raise ValueError("无法开始更新")
        except Exception:
            if not (work/"image").is_mount():
                shutil.rmtree(work, ignore_errors=True)
            raise
        self.work = work
        self.state = "restarting"
        self.notify("restarting", data["version"])
