"""Exercise the final native installer in a disposable CI profile, without login registration."""
import os
from pathlib import Path
import socket
import sys
import tempfile
import time

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runner import workspace_update as up
from runner.workspace_desktop import connect, PORT


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run only on a disposable CI machine")
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        os.environ.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home))
        target = up.installed_path()
        assert target.is_relative_to(home)
        target.parent.mkdir(parents=True, exist_ok=True)
        # The previous version is a sentinel. No real user program is replaced.
        target.touch()
        config = home/".kasi-workspace"/"lan.json"
        config.parent.mkdir()
        config.write_bytes(b"fixture")
        work = Path(tempfile.mkdtemp(prefix=up.PREFIX, dir=target.parent))
        system = "windows" if sys.platform == "win32" else "mac-arm64"
        candidate = work / target.name
        up.unpack(Path("installers").resolve()/up.INSTALLERS[system], candidate)
        origin = "http://127.0.0.1:1"
        worker = up.launch(candidate, "--apply-update", origin)
        try:
            assert up.wait_file(work/"waiting", 90, worker)
            (work/"release").touch()
            assert worker.wait(timeout=125) == 0 and (work/"ready").is_file()
            assert (work/("previous"+target.suffix)).read_bytes() == b""
            assert config.read_bytes() == b"fixture"
            assert connect(origin) and not connect("https://other.example")
            print("Packaged upgrade, restart, binding preservation and origin checks passed", flush=True)
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=15)
            # Stop only the installed copy in this test's unique profile.
            processes = []
            for proc in psutil.process_iter(["exe"]):
                if proc.info["exe"] and Path(proc.info["exe"]).resolve() == up.executable(target):
                    processes.append(proc)
            for proc in processes:
                try:
                    proc.terminate()
                except psutil.NoSuchProcess:
                    pass
            psutil.wait_procs(processes, timeout=15)
            time.sleep(1)


if __name__ == "__main__":
    main()
