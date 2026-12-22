"""OCR the learner's remote-desktop screenshot for text-only model gateways."""

import io
import subprocess
import tarfile

from .ai_cache import cache_get_json, cache_set_json, ocr_cache_key
from .snapshot_exec import bounded_exec_run

CAPTURE_SCRIPT = "/usr/local/lib/windows-lab/screenshot.py"
CONTAINER_PATH = "/tmp/aisecedu-tutor-screenshot.png"
OCR_TIMEOUT = 12
OCR_CACHE_TTL_SECONDS = 600


def _extract_png_from_tar_bytes(payload):
    with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
        member = next((item for item in archive.getmembers() if item.isfile()), None)
        if member is None:
            return b""
        extracted = archive.extractfile(member)
        return extracted.read() if extracted else b""


def screen_text(container, *, timeout=OCR_TIMEOUT):
    if container is None:
        return ""
    try:
        bounded_exec_run(
            container,
            ["python3", CAPTURE_SCRIPT, "--output", CONTAINER_PATH, "--timeout", "20"],
            user="0",
            max_output_bytes=64 * 1024,
            wall_timeout=22,
        )
        stream, _stat = container.get_archive(CONTAINER_PATH)
        payload = b"".join(chunk for chunk in stream)
    except Exception:
        return ""
    if not payload:
        return ""
    try:
        png = _extract_png_from_tar_bytes(payload)
    except Exception:
        return ""
    if not png:
        return ""
    cache_key = ocr_cache_key(png)
    cached = cache_get_json(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("text"), str):
        return cached["text"][:4000]
    try:
        result = subprocess.run(
            ["/usr/bin/tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6"],
            input=png,
            capture_output=True,
            timeout=timeout,
        )
        text = result.stdout.decode("utf-8", "replace").strip()[:4000]
        if result.returncode == 0:
            cache_set_json(cache_key, {"text": text}, OCR_CACHE_TTL_SECONDS)
        return text
    except Exception:
        return ""
