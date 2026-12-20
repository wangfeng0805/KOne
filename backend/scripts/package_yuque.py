"""Build one portable extension for both current and bookmarked download URLs."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "chrome-yuque"


def build():
    version = json.loads((SRC / "manifest.json").read_text())["version"]
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        for filename in ("manifest.json", "worker.js", "workbench.js", "setup.js", "bridge.js", "popup.html", "popup.js"):
            package.write(SRC / filename, "chrome-yuque/" + filename)
    for suffix in ("", "-1.3"):
        dest = ROOT / "frontend" / f"kasiqa-yuque-extension{suffix}.zip"
        temp = dest.with_suffix(".tmp")
        temp.write_bytes(buffer.getvalue())
        temp.replace(dest)
        print(version, dest.name)


if __name__ == "__main__":
    build()
