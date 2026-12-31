"""Private, resumable figure preparation. Never give WeChat a logged-in project URL."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import unquote, urlsplit

import pyvips as vips

from src.core.file_utils import atomic_write_with_retry, read_json, write_json_atomic, write_text_atomic
from src.core.public_resources import UnsafeResourceError, fetch_public_bytes


MAX_INPUT = 32 * 1024 * 1024
MAX_STILL = 2 * 1024 * 1024
MAX_GIF = 9 * 1024 * 1024
_animation_lock = threading.Lock()
LIFETIME = 48 * 3600
NAME = re.compile(r"[a-f0-9]{64}\.(?:png|jpg|gif)")
TICKET = re.compile(r"[a-f0-9]{48}")
_POST_THUMBNAIL = re.compile(r"https://pbs\.substack\.com/media/([A-Za-z0-9_-]{8,64}\.(?:jpe?g|png|webp|gif))")


def _source(pm, project, url):
    """Only bounded public HTTP(S), raster data, or this project's own image files."""
    if url.startswith("data:"):
        if len(url) > MAX_INPUT * 1.4 or not re.match(r"data:image/(?:jpeg|png|gif|webp|avif);base64,", url):
            raise ValueError("Invalid inline figure")
        return base64.b64decode(url.partition(",")[2], validate=True)
    parts = urlsplit(url)
    if parts.scheme in ("https", "http"):
        try:
            data, _ = fetch_public_bytes(url, timeout=22, max_bytes=MAX_INPUT)
        except UnsafeResourceError as exc:
            # An embedded post can outlive the newsletter's image mirror. Only
            # retry its exact public media identifier, with the same fetch limits.
            media = _POST_THUMBNAIL.fullmatch(url)
            if not media or not re.fullmatch(r"Resource HTTP status (?:403|404|410)", str(exc)):
                raise
            data, _ = fetch_public_bytes("https://pbs.twimg.com/media/" + media[1], timeout=22, max_bytes=MAX_INPUT)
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


def _gif(raw, image):
    """Keep every delay, including long pauses in animated charts."""
    pages = image.get_n_pages()
    pixels = image.width * image.get_page_height() * pages
    # High frame-rate GIFs can exceed 500 frames in less than 20 seconds.
    # Keep the aggregate decode budget and the stricter limit on other codecs.
    if pages > (750 if raw.startswith(b"GIF") else 500) or pixels > 320_000_000:
        raise ValueError("Animation too large")
    if raw.startswith(b"GIF") and len(raw) <= MAX_GIF:
        vips.Image.gifload_buffer(raw, n=-1, fail_on="error", access="sequential").avg()
        return raw, "gif"
    scale = min(1, (MAX_GIF / len(raw)) ** .5, (65_000_000 / pixels) ** .5)
    for attempt in range(3):
        width = max(1, round(image.width * scale * .84 ** attempt))
        frames = vips.Image.thumbnail_buffer(raw, width, option_string="n=-1", fail_on="error")
        # Prefer the original palette depth on ordinary charts. For long
        # video-like animations trade a few colours for readable dimensions.
        compact = pages > 500 or attempt == 2
        encoded = frames.gifsave_buffer(page_height=frames.get_page_height(), keep="none",
                                        keep_duplicate_frames=True, dither=0, effort=3,
                                        bitdepth=7 if compact else 8, interframe_maxerror=10 if compact else 0)
        if len(encoded) <= MAX_GIF:
            check = vips.Image.gifload_buffer(encoded)
            if (check.get_n_pages() != pages or check.get("delay") != image.get("delay")
                    or check.get("loop") != image.get("loop")):
                raise ValueError("Animation timing changed")
            return encoded, "gif"
    raise ValueError("Animation still too large")


def normalize(raw):
    """Use only explicit raster decoders. Preserve transparency and sharp chart labels."""
    if not raw or len(raw) > MAX_INPUT:
        raise ValueError("Invalid size")
    if raw.startswith(b"\xff\xd8\xff"):
        loader = vips.Image.jpegload_buffer
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        loader = vips.Image.pngload_buffer
    elif raw.startswith((b"GIF87a", b"GIF89a")):
        loader = vips.Image.gifload_buffer
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        loader = vips.Image.webpload_buffer
    elif raw[4:12] == b"ftypavif":
        loader = vips.Image.heifload_buffer
    else:
        raise ValueError("Expected a raster figure")
    image = loader(raw, fail_on="error", access="sequential")
    if image.width * image.height > 24_000_000:
        raise ValueError("Oversized bitmap")
    if image.get_n_pages() > 1:
        with _animation_lock:
            return _gif(raw, image)
    bitmap = image.autorot().thumbnail_image(2560, height=4096, size="down").copy_memory()
    if not raw.startswith(b"\xff\xd8\xff"):
        out = bitmap.pngsave_buffer(keep="none", compression=4)
        if len(out) <= MAX_STILL:
            return out, "png"
    bitmap = bitmap.colourspace("srgb")
    if bitmap.hasalpha():
        bitmap = bitmap.flatten(background=[255, 255, 255])
    for quality in (95, 90, 85, 80, 75):
        out = bitmap.jpegsave_buffer(Q=quality, keep="none", subsample_mode="off")
        if len(out) <= MAX_STILL:
            return out, "jpg"
        bitmap = bitmap.resize(.84)
    raise ValueError("Figure too large")


def size(path):
    header = vips.Image.new_from_file(str(path))
    return str(header.width), str(header.get_page_height())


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
