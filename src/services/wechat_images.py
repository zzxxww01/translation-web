"""Private, resumable figure preparation. Never give WeChat a logged-in project URL."""
from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageOps

from src.core.file_utils import atomic_write_with_retry, read_json, write_json_atomic, write_text_atomic
from src.core.public_resources import fetch_public_bytes


MAX_INPUT = 32 * 1024 * 1024
MAX_STILL = 2 * 1024 * 1024
MAX_GIF = 9 * 1024 * 1024
_animation_lock = threading.Lock()
LIFETIME = 48 * 3600
NAME = re.compile(r"[a-f0-9]{64}\.(?:png|jpg|gif)")
TICKET = re.compile(r"[a-f0-9]{48}")


def _source(pm, project, url):
    """Only bounded public HTTP(S), raster data, or this project's own image files."""
    if url.startswith("data:"):
        if len(url) > MAX_INPUT * 1.4 or not re.match(r"data:image/(?:jpeg|png|gif|webp|avif);base64,", url):
            raise ValueError("Invalid inline figure")
        return base64.b64decode(url.partition(",")[2], validate=True)
    parts = urlsplit(url)
    if parts.scheme in ("https", "http"):
        data, _ = fetch_public_bytes(url, timeout=22, max_bytes=MAX_INPUT)
        return data
    if parts.netloc or parts.scheme:
        raise ValueError("Not a project figure")
    local = unquote(parts.path).removeprefix(f"/api/projects/{project}/assets/").removeprefix(f"/projects/{project}/")
    if Path(local).suffix.lower() not in {".jpeg", ".jpg", ".png", ".gif", ".webp", ".avif"}:
        raise ValueError("Not a raster figure")
    path = pm.resolve_project_asset(project, local)
    if path.stat().st_size > MAX_INPUT:
        raise ValueError("Oversized figure")
    return path.read_bytes()


def _gif(image, raw):
    if image.format != "GIF":
        raise ValueError("Animation cannot be preserved")
    for n in range(500):
        if image.width * image.height * (n + 1) > 320_000_000:
            raise ValueError("Animation too large")
        image.load()
        try:
            image.seek(n + 1)
        except EOFError:
            break
    else:
        raise ValueError("Animation too long")
    if len(raw) <= MAX_GIF:
        return raw, "gif"
    # Do not drop frames. Keep frame delays and pauses, limiting peak memory across workers.
    count = n + 1
    scale = min((MAX_GIF / len(raw)) ** .5, (45_000_000 / (image.width * image.height * count)) ** .5)
    loop = {"loop": image.info["loop"]} if "loop" in image.info else {}
    for attempt in range(3):
        size = tuple(max(1, round(d * scale * .84 ** attempt)) for d in image.size)
        frames, delays = [], []
        for i in range(count):
            image.seek(i)
            delays.append(image.info.get("duration", 100))
            rgba = image.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
            rgb = Image.new("RGB", size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
            frame = rgb.quantize(colors=192, method=Image.Quantize.FASTOCTREE)
            frame.info.clear()
            frames.append(frame)
        out = io.BytesIO()
        frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:],
                       duration=delays, optimize=False, disposal=1, **loop)
        if out.tell() <= MAX_GIF:
            return out.getvalue(), "gif"
    raise ValueError("Animation still too large")


def normalize(raw):
    """Decode before accepting. Preserve graphs as PNG where possible and keep GIF motion."""
    if not raw or len(raw) > MAX_INPUT:
        raise ValueError("Invalid size")
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP", "GIF", "AVIF"]) as opened:
        if opened.width * opened.height > 24_000_000:
            raise ValueError("Oversized bitmap")
        opened.verify()
    with Image.open(io.BytesIO(raw)) as image:
        if getattr(image, "is_animated", False):
            with _animation_lock:
                return _gif(image, raw)
        image.load()
        normalized = ImageOps.exif_transpose(image)
        normalized.thumbnail((2560, 4096), Image.Resampling.LANCZOS)
        alpha = "A" in normalized.getbands() or "transparency" in normalized.info
        normalized = normalized.convert("RGBA" if alpha else "RGB")
        normalized.info.clear()
        out = io.BytesIO()
        if image.format != "JPEG" or alpha:
            normalized.save(out, format="PNG", compress_level=4)
            if out.tell() <= MAX_STILL:
                return out.getvalue(), "png"
        if alpha:
            white = Image.new("RGB", normalized.size, "white")
            white.paste(normalized, mask=normalized.getchannel("A"))
            normalized = white
        for quality in (95, 90, 85, 80, 75):
            out = io.BytesIO()
            normalized.save(out, format="JPEG", quality=quality, subsampling=0)
            if out.tell() <= MAX_STILL:
                return out.getvalue(), "jpg"
            normalized.thumbnail((int(normalized.width * .84) or 1, int(normalized.height * .84) or 1))
        raise ValueError("Figure too large")


def asset(root: Path, name: str) -> Path:
    if not NAME.fullmatch(name):
        raise FileNotFoundError()
    path = root / "images" / name
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise FileNotFoundError()
    return path


def cache(root, pm, project, url):
    remote = url.startswith(("https://", "http://"))
    ref = root / "refs" / hashlib.sha256(url.encode()).hexdigest()
    if remote and ref.is_file():
        try:
            return asset(root, ref.read_text(encoding="ascii")).name
        except FileNotFoundError:
            pass
    data, ext = normalize(_source(pm, project, url))
    name = hashlib.sha256(data).hexdigest() + "." + ext
    path = root / "images" / name
    if not path.exists() or path.stat().st_size != len(data):
        atomic_write_with_retry(path, lambda temp: temp.write_bytes(data))
    if remote:
        write_text_atomic(ref, name)
    return name


def grant(root, names):
    """Mint a short-lived, unguessable read capability only on the copy gesture."""
    for name in set(names):
        asset(root, name)
    if not names:
        return ""
    key = secrets.token_hex(24)
    target = root / "grants" / hashlib.sha256(key.encode()).hexdigest()
    write_json_atomic(target, dict(until=time.time() + LIFETIME, images=sorted(set(names))), indent=None)
    return key


def redeem(root, key, name):
    if not TICKET.fullmatch(key):
        raise FileNotFoundError()
    entry = read_json(root / "grants" / hashlib.sha256(key.encode()).hexdigest())
    if entry["until"] <= time.time() or name not in entry["images"]:
        raise FileNotFoundError()
    return asset(root, name)


def expire(root):
    cutoff = time.time() - LIFETIME - 3600
    for file in (root / "grants").glob("*"):
        if re.fullmatch(r"[a-f0-9]{64}", file.name) and file.stat().st_mtime < cutoff:
            file.unlink(missing_ok=True)
