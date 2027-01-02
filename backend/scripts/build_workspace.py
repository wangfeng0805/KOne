"""Build on a clean native host, run the bundled self-test, then stage the installer."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

entry = Path(__file__).resolve().parents[1] / "runner/workspace_desktop.py"


def run(*args):
    subprocess.run(args, check=True, timeout=600)


def build():
    mac = sys.platform == "darwin"
    if not mac and sys.platform != "win32":
        raise SystemExit("Build on Windows x64 or macOS")
    out = Path("installers").resolve()
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        options = ["--onedir", "--osx-bundle-identifier", "com.kasione.workspace"] if mac else ["--onefile"]
        run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--noupx",
            "--name", "KasiOne", "--distpath", tmp, "--workpath", tmp/"build", "--specpath", tmp,
            "--hidden-import", "_cffi_backend", "--collect-data", "docx", *options, entry)
        if mac:
            app = tmp / "KasiOne.app"
            run("codesign", "--force", "--deep", "--sign", "-", app)
            run("codesign", "--verify", "--deep", "--strict", app)
            run(app / "Contents/MacOS/KasiOne", "--self-test")
            arch = {"arm64":"AppleSilicon","x86_64":"Intel"}[platform.machine()]
            run("hdiutil", "create", "-ov", "-format", "UDZO", "-volname", "KASI ONE",
                "-srcfolder", app, out / f"KasiOne-{arch}.dmg")
        else:
            exe = tmp / "KasiOne.exe"
            run(exe, "--self-test")
            import shutil
            shutil.copy2(exe, out / "KasiOne-Setup.exe")


if __name__ == "__main__":
    build()
