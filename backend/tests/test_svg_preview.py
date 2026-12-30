"""Image-only decoding in an isolated browser. No production data or services."""
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import threading

from fastapi import HTTPException
from PIL import Image
import pytest

from app.services import svg_preview as preview


def svg(content="", width=320, height=120):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
            f'{content}</svg>').encode()


def picture(data):
    png = preview.render(data)
    assert b'<svg' not in png
    image = Image.open(BytesIO(png))
    assert image.format == "PNG"
    return image.convert("RGB")


@pytest.fixture
def chrome():
    # Rendering is optional on API-only installations. Fail on actual rendering regressions.
    if not shutil.which("node") or not (preview._SCRIPT.parents[2] / "node_modules/playwright").is_dir():
        pytest.skip("Node + Playwright not installed")
    if not (shutil.which("google-chrome") or Path("/Applications/Google Chrome.app").is_dir()
            or Path("/opt/google/chrome/chrome").is_file()):
        pytest.skip("Chrome not installed")


def test_foreign_object_labels_survive_but_svg_cannot_run_scripts(chrome):
    data = svg("""
      <rect width="320" height="120" fill="white" id="base"/>
      <script>document.getElementById('base').setAttribute('fill','red')</script>
      <a href="https://example.invalid/">
        <foreignObject x="10" y="10" width="280" height="70">
          <div xmlns="http://www.w3.org/1999/xhtml" style="font-size:30px;color:black">流程图 ABC</div>
        </foreignObject>
      </a>
    """)
    im = picture(data)
    assert im.size == (320, 120)
    assert im.getpixel((310, 110)) == (255, 255, 255)
    assert im.crop((10, 10, 290, 80)).convert("L").getextrema()[0] < 40


def test_bounds_long_edge_and_ignores_external_images(chrome, tmp_path):
    path = tmp_path / "local.png"
    Image.new("RGB", (4, 4), "red").save(path)
    data = svg(f"""
      <rect width="4096" height="128" fill="blue"/>
      <image href="{path.as_uri()}" width="128" height="128"/>
      <image href="https://example.invalid/no.png" x="128" width="128" height="128"/>
    """, 4096, 128)
    im = picture(data)
    assert im.size == (2048, 64)
    # Chrome may draw a missing-image glyph. Both references must fail identically.
    assert im.crop((0, 0, 64, 64)).tobytes() == im.crop((64, 0, 128, 64)).tobytes()
    assert im.getpixel((32, 32)) != (255, 0, 0)
    assert im.getpixel((2000, 32)) == (0, 0, 255)


@pytest.mark.parametrize("body", [b"", b"<html/>", svg(" " * (2 * 1024**2)),
                                  b'<!DOCTYPE svg [<!ENTITY label "text">]>' + svg()])
def test_invalid_input_never_starts_browser(body, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected child"))
    with pytest.raises(HTTPException) as exc:
        preview.render(body)
    assert exc.value.status_code == 404


def test_broken_svg_has_no_raw_fallback(chrome):
    with pytest.raises(HTTPException) as exc:
        preview.render(b'<svg xmlns="http://www.w3.org/2000/svg"><rect>')
    assert exc.value.status_code == 404


def test_missing_browser_software_and_saturation(monkeypatch):
    monkeypatch.setattr(preview.shutil, "which", lambda *a, **kw: None)
    with pytest.raises(HTTPException) as exc:
        preview.render(svg())
    assert exc.value.status_code == 503
    monkeypatch.setattr(preview.shutil, "which", lambda *a, **kw: "node")
    monkeypatch.setattr(Path, "is_dir", lambda _: True)
    monkeypatch.setattr(preview, "_SLOTS", threading.BoundedSemaphore(0))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected child"))
    with pytest.raises(HTTPException) as exc:
        preview.render(svg())
    assert exc.value.status_code == 503


def test_hung_child_gets_graceful_then_forced_exit_and_slot_is_released(monkeypatch):
    from unittest.mock import MagicMock

    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(preview, "_SLOTS", slots)
    monkeypatch.setattr(preview.shutil, "which", lambda *a, **kw: "node")
    monkeypatch.setattr(Path, "is_dir", lambda _: True)
    monkeypatch.setenv("DATABASE_URL", "test-only")
    start = MagicMock()
    child = start.return_value.__enter__.return_value
    child.communicate.side_effect = child.wait.side_effect = subprocess.TimeoutExpired("node", 1)
    monkeypatch.setattr(subprocess, "Popen", start)
    with pytest.raises(HTTPException) as exc:
        preview.render(svg())
    assert exc.value.status_code == 503
    assert "DATABASE_URL" not in start.call_args.kwargs["env"]
    child.terminate.assert_called_once()
    child.kill.assert_called_once()
    assert slots.acquire(False)
