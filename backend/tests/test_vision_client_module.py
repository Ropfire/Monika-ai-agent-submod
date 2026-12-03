"""Tests for the opt-in Ren'Py 6.99 / Python 2.7.10 VLM vision client module."""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import textwrap
from pathlib import Path
from types import SimpleNamespace

from backend.perception.vision import PNG_MAGIC, decode_validated_image_base64, detect_image_mime

REPO_ROOT = Path(__file__).resolve().parents[2]
PRIMARY_RPY = REPO_ROOT / "game" / "Submods" / "MAICA_ChatSubmod" / "vision_client.rpy"
RELEASE_RPY = REPO_ROOT / "MAS_0.12.18_RU" / "game" / "Submods" / "MAICA_ChatSubmod" / "vision_client.rpy"
GAME_RPY = Path(r"C:\games\Monya 12.18\game\Submods\MAICA_ChatSubmod\vision_client.rpy")


def _extract_init_python_blocks(rpy_text: str) -> list[str]:
    """Extract all top-level `init ... python:` blocks from a .rpy file."""
    lines = rpy_text.splitlines()
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("init ") and stripped.endswith("python:") and not line.startswith(" "):
            block_lines: list[str] = []
            i += 1
            while i < len(lines):
                cur = lines[i]
                if cur.strip() == "":
                    block_lines.append("")
                    i += 1
                    continue
                if cur.startswith("    ") or cur.startswith("\t"):
                    block_lines.append(cur)
                    i += 1
                else:
                    break
            blocks.append(textwrap.dedent("\n".join(block_lines)))
        else:
            i += 1
    return blocks


def _load_vision_client_namespace() -> dict:
    """Execute the `init -1 python:` block of vision_client.rpy in an isolated namespace."""
    text = PRIMARY_RPY.read_text(encoding="utf-8")
    blocks = _extract_init_python_blocks(text)
    assert blocks, "Expected at least one init python block in vision_client.rpy"
    ns: dict = {}
    exec(compile(blocks[0], str(PRIMARY_RPY), "exec"), ns)
    return ns


def test_vision_client_utf8_no_bom_and_three_way_sync():
    paths = [PRIMARY_RPY, RELEASE_RPY, GAME_RPY]
    hashes: list[str] = []
    for path in paths:
        assert path.is_file(), f"Missing vision_client.rpy at {path}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}"
        raw.decode("utf-8")
        hashes.append(hashlib.sha256(raw).hexdigest())
    assert len(set(hashes)) == 1, f"3-way SHA-256 mismatch: {hashes}"


def test_vision_client_strict_python27_syntax_and_no_disk_writes():
    text = PRIMARY_RPY.read_text(encoding="utf-8")
    blocks = _extract_init_python_blocks(text)
    assert len(blocks) >= 3, "Expected init -1, init 5, and init 11 python blocks"

    for idx, block in enumerate(blocks):
        tree = ast.parse(block, filename=f"vision_client.rpy#block{idx}")
        for node in ast.walk(tree):
            assert not isinstance(node, ast.JoinedStr), "f-strings are forbidden in Ren'Py Python 2.7"
            assert not isinstance(
                node,
                (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith),
            ), "async/await syntax is forbidden in Ren'Py Python 2.7"
            assert not isinstance(node, ast.AnnAssign), "Type annotations are forbidden in Ren'Py Python 2.7"
            if isinstance(node, ast.FunctionDef):
                assert node.returns is None, f"Return type hint forbidden on {node.name}"
                for arg in node.args.args + node.args.kwonlyargs:
                    assert arg.annotation is None, f"Arg type hint forbidden on {node.name}.{arg.arg}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "pathlib", "pathlib is forbidden in Python 2.7"
            if isinstance(node, ast.ImportFrom):
                assert node.module != "pathlib", "pathlib is forbidden in Python 2.7"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "open", "RAM-only vision_client.rpy must never open files on disk"


def test_vision_client_event_registration_is_opt_in():
    text = PRIMARY_RPY.read_text(encoding="utf-8")
    assert 'eventlabel="monika_ai_show_screen"' in text
    assert 'Показать экран Монике' in text
    assert "pool=True" in text
    assert "unlocked=True" in text
    assert "label monika_ai_show_screen:" in text
    assert "threading.Thread" not in text, "Vision capture must be strictly opt-in, never background-threaded"


def test_pure_python_png_encoder_accepted_by_backend_vision():
    ns = _load_vision_client_namespace()
    encode_rgb_png = ns["_mas_ai_encode_rgb_png"]
    bgra_to_rgb = ns["_mas_ai_bgra_to_rgb_downscaled"]

    # Build a 4x4 BGRA test image (each pixel: B=0x11, G=0x22, R=0x33, A=0xFF)
    pixel_bgra = b"\x11\x22\x33\xff"
    bgra_buf = pixel_bgra * (4 * 4)

    out_w, out_h, rgb_bytes = bgra_to_rgb(bgra_buf, 4, 4, step=2)
    assert (out_w, out_h) == (2, 2)
    assert rgb_bytes == (b"\x33\x22\x11" * 4)

    png_bytes = encode_rgb_png(out_w, out_h, rgb_bytes)
    assert png_bytes.startswith(PNG_MAGIC)
    assert detect_image_mime(png_bytes) == "image/png"

    b64_text = base64.b64encode(png_bytes).decode("ascii")
    decoded_raw, decoded_mime = decode_validated_image_base64(b64_text)
    assert decoded_mime == "image/png"
    assert decoded_raw == png_bytes


def test_vision_worker_handles_200_403_and_401():
    ns = _load_vision_client_namespace()
    encode_rgb_png = ns["_mas_ai_encode_rgb_png"]
    worker = ns["_mas_ai_send_vision_worker"]

    sample_png = encode_rgb_png(2, 2, b"\xaa\xbb\xcc" * 4)
    sample_b64 = base64.b64encode(sample_png).decode("ascii")
    logged_actions: list[tuple] = []
    sent_requests: list[dict] = []

    class FakeResponse:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self.content = json.dumps(body).encode("utf-8")

        def close(self) -> None:
            pass

    def make_requests_stub(status_code: int, body: dict):
        def _post(url, data=None, headers=None, timeout=None, allow_redirects=True):
            sent_requests.append(
                {
                    "url": url,
                    "data": data,
                    "headers": headers,
                    "timeout": timeout,
                    "allow_redirects": allow_redirects,
                }
            )
            return FakeResponse(status_code, body)

        return SimpleNamespace(post=_post)

    ns["mas_ai_backend_base_url"] = lambda: "http://127.0.0.1:23333"
    ns["mas_ai_telemetry_endpoint_allowed"] = lambda url: True
    ns["mas_ai_telemetry_authorization"] = lambda: "Bearer " + ("t" * 40)
    ns["mas_ai_capture_screen_png_base64"] = lambda: (sample_b64, len(sample_png), 2, 2)
    ns["mas_ai_log_action"] = lambda action, details=None, status="ok": logged_actions.append(
        (action, details, status)
    )

    # 1. HTTP 200 success
    ns["requests"] = make_requests_stub(
        200,
        {
            "accepted": True,
            "summary": "На экране открыт редактор кода.",
            "provider": "cliproxy",
            "model": "nvidia/nemotron-3.5-super-vl:free",
            "updated_at": "2026-12-02T18:00:00+00:00",
        },
    )
    res_ok = worker("Что тут открыто?")
    assert res_ok["ok"] is True
    assert res_ok["status_code"] == 200
    assert res_ok["summary"] == "На экране открыт редактор кода."
    assert sent_requests[-1]["url"] == "http://127.0.0.1:23333/api/perception/vision"
    assert sent_requests[-1]["allow_redirects"] is False
    assert sent_requests[-1]["headers"]["Authorization"] == "Bearer " + ("t" * 40)
    assert logged_actions[-1][0] == "client.vision.analyze"
    assert logged_actions[-1][2] == "ok"

    # 2. HTTP 403 allow_screenshots disabled
    ns["requests"] = make_requests_stub(
        403,
        {"detail": "Vision screenshots are disabled (allow_screenshots=False)"},
    )
    res_403 = worker("")
    assert res_403["ok"] is False
    assert res_403["error_kind"] == "disabled"
    assert res_403["status_code"] == 403

    # 3. HTTP 401 invalid credentials
    ns["requests"] = make_requests_stub(
        401,
        {"detail": "Invalid telemetry credentials"},
    )
    res_401 = worker("")
    assert res_401["ok"] is False
    assert res_401["error_kind"] == "auth"
    assert res_401["status_code"] == 401
