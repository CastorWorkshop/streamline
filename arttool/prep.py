"""Image preparation for a specific TV.

painting: never crop, never colour-correct. Fit the whole work inside the TV's
          resolution (downscale only), convert to sRGB, light unsharp mask if
          it was downscaled. The TV draws the house matte around it.
photo:    fill 16:9 by cropping around a focus point (0..1, default centre),
          resize to the TV's resolution, gentle auto-level. No matte.

Output is always a baseline JPEG. Originals are never modified.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
from pathlib import Path

from PIL import Image, ImageCms, ImageFilter, ImageOps

try:  # optional HEIC support
    from pillow_heif import register_heif_opener  # type: ignore

    register_heif_opener()
except Exception:  # noqa: BLE001
    pass

PREP_VERSION = 4  # bump to force re-prep/re-upload after changing the algorithm

_SRGB = ImageCms.createProfile("sRGB")


def check_image(path: str | Path) -> tuple[int, int]:
    """Size of an image file without decoding it. Raises ValueError for files
    that aren't images or exceed Pillow's decompression-bomb limit."""
    try:
        with Image.open(path) as im:
            w, h = im.size
    except Image.DecompressionBombError as e:
        raise ValueError("image is too large to process safely") from e
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"not a readable image ({type(e).__name__})") from e
    if Image.MAX_IMAGE_PIXELS and w * h > Image.MAX_IMAGE_PIXELS:
        raise ValueError(f"image is too large ({w}x{h}); please use one under "
                         f"{Image.MAX_IMAGE_PIXELS // 1_000_000} megapixels")
    return w, h


def load_image(path: str | Path, min_side: int | None = None) -> Image.Image:
    """Open, rotate upright and convert to sRGB. With min_side, big JPEGs are
    decoded at a reduced scale (JPEG draft mode) that still keeps both sides
    >= min_side, so large phone photos don't need full-size decoding."""
    check_image(path)
    im = Image.open(path)
    if min_side and im.format == "JPEG":
        im.draft("RGB", (min_side, min_side))
    im = ImageOps.exif_transpose(im)
    return to_srgb(im)


def to_srgb(im: Image.Image) -> Image.Image:
    """Convert to 8-bit RGB in sRGB, honouring an embedded ICC profile."""
    icc = im.info.get("icc_profile")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            if im.mode not in ("RGB", "CMYK"):
                im = im.convert("RGB")
            im = ImageCms.profileToProfile(im, src, _SRGB, outputMode="RGB",
                                           renderingIntent=ImageCms.Intent.PERCEPTUAL)
        except Exception:  # noqa: BLE001 - bad profile: fall back to plain convert
            im = im.convert("RGB")
    return im.convert("RGB") if im.mode != "RGB" else im


def crop_box_16x9(w: int, h: int, focus=(0.5, 0.5), aspect=16 / 9):
    """Largest box with `aspect` inside w x h, centred on focus, clamped to edges."""
    fx, fy = focus
    if w / h > aspect:  # too wide: crop width
        cw, ch = round(h * aspect), h
    else:               # too tall: crop height
        cw, ch = w, round(w / aspect)
    left = min(max(round(fx * w - cw / 2), 0), w - cw)
    top = min(max(round(fy * h - ch / 2), 0), h - ch)
    return (left, top, left + cw, top + ch)


def fit_size(w: int, h: int, max_w: int, max_h: int):
    """Downscale-only fit inside max_w x max_h, keeping aspect."""
    scale = min(max_w / w, max_h / h, 1.0)
    return max(1, round(w * scale)), max(1, round(h * scale))


def is_screen_aspect(w: int, h: int, tv_w: int = 16, tv_h: int = 9, tol: float = 0.01) -> bool:
    """True if w x h has the screen's aspect ratio (within 1%)."""
    return h > 0 and abs((w / h) / (tv_w / tv_h) - 1) <= tol


def edge_colour(im: Image.Image, strip: int = 3) -> tuple[int, int, int]:
    """Median colour of a thin strip around the image's edges."""
    w, h = im.size
    s = max(1, min(strip, w // 4 or 1, h // 4 or 1))
    pixels = []
    for box in ((0, 0, w, s), (0, h - s, w, h), (0, 0, s, h), (w - s, 0, w, h)):
        pixels.extend(im.crop(box).getdata())
    return tuple(sorted(p[c] for p in pixels)[len(pixels) // 2] for c in range(3))


def parse_colour(value: str) -> tuple[int, int, int]:
    v = value.lstrip("#")
    if len(v) != 6:
        raise ValueError(f"bad colour {value!r}")
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def prep_painting(im: Image.Image, tv_w: int, tv_h: int, sharpen: bool = True,
                  border: str = "auto") -> Image.Image:
    """Never crops, never colour-corrects. Fits the whole work; unless
    border == "none", fills the rest of the screen with a plain colour."""
    w, h = im.size
    if border and border != "none":
        scale = min(tv_w / w, tv_h / h)  # fit, up or down: the TV would scale anyway
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    else:
        nw, nh = fit_size(w, h, tv_w, tv_h)
    if (nw, nh) != (w, h):
        downscaled = nw < w
        im = im.resize((nw, nh), Image.LANCZOS)
        if sharpen and downscaled:
            im = im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=35, threshold=3))
    if border and border != "none" and (nw, nh) != (tv_w, tv_h):
        colour = edge_colour(im) if border == "auto" else parse_colour(border)
        canvas = Image.new("RGB", (tv_w, tv_h), colour)
        canvas.paste(im, ((tv_w - nw) // 2, (tv_h - nh) // 2))
        im = canvas
    return im


def prep_photo(im: Image.Image, tv_w: int, tv_h: int, focus=(0.5, 0.5),
               autolevel: bool = True) -> Image.Image:
    box = crop_box_16x9(*im.size, focus=focus, aspect=tv_w / tv_h)
    im = im.crop(box)
    if im.size != (tv_w, tv_h):
        im = im.resize((tv_w, tv_h), Image.LANCZOS)
    if autolevel:
        im = gentle_autolevel(im)
    return im


def gentle_autolevel(im: Image.Image, strength: float = 0.4) -> Image.Image:
    """Mild levels fix: only for images whose tones don't already span the range,
    and then only part of the way (blend with the original). Works on luminance
    (preserve_tone) so colours don't shift."""
    hist = im.convert("L").histogram()
    total = sum(hist)
    lo_n = hi_n = 0.005 * total
    acc, lo = 0, 0
    for i, n in enumerate(hist):
        acc += n
        if acc > lo_n:
            lo = i
            break
    acc, hi = 0, 255
    for i in range(255, -1, -1):
        acc += hist[i]
        if acc > hi_n:
            hi = i
            break
    if lo <= 10 and hi >= 245:
        return im
    auto = ImageOps.autocontrast(im, cutoff=(0.5, 0.5), preserve_tone=True)
    return Image.blend(im, auto, strength)


def encode_jpeg(im: Image.Image, quality: int = 92) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True, progressive=False,
            subsampling=0 if quality >= 90 else 2, icc_profile=ImageCms.ImageCmsProfile(_SRGB).tobytes())
    return buf.getvalue()


def file_sha(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prep_key(original_sha: str, ctype: str, tv_w: int, tv_h: int, type_conf: dict,
             image_meta: dict, quality: int) -> str:
    """Stable hash of everything that affects the prepped output (and the matte)."""
    payload = {
        "v": PREP_VERSION, "sha": original_sha, "type": ctype, "size": [tv_w, tv_h],
        "q": quality,
        "focus": image_meta.get("focus") if ctype == "photo" else None,
        "conf": {k: type_conf.get(k) for k in sorted(type_conf)
                 if k not in ("brightness", "color_temperature")},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _is_srgb_or_untagged(im: Image.Image) -> bool:
    icc = im.info.get("icc_profile")
    if not icc:
        return True
    try:
        desc = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc)))
        return "srgb" in desc.lower()
    except Exception:  # noqa: BLE001
        return False


def passthrough_bytes(path: str | Path, tv_w: int, tv_h: int) -> bytes | None:
    """The original file, unchanged, if it is already a TV-ready JPEG: exactly
    tv_w x tv_h, upright, RGB, sRGB (or untagged)."""
    with Image.open(path) as im:
        if (im.format == "JPEG" and im.size == (tv_w, tv_h) and im.mode == "RGB"
                and (im.getexif().get(0x0112, 1) in (0, 1)) and _is_srgb_or_untagged(im)):
            return Path(path).read_bytes()
    return None


def prepare(path: str | Path, ctype: str, tv_w: int, tv_h: int, type_conf: dict,
            image_meta: dict | None = None, quality: int = 92) -> bytes:
    image_meta = image_meta or {}
    if ctype == "painting":
        same = passthrough_bytes(path, tv_w, tv_h)
        if same is not None:
            return same   # exact screen-size sRGB JPEG: sent untouched
    im = load_image(path, max(tv_w, tv_h))
    if ctype == "painting" and is_screen_aspect(*im.size, tv_w, tv_h) and im.size != (tv_w, tv_h):
        # 16:9 work at another size (e.g. 4K master for a 1080p TV):
        # a plain resize, no padding, no sharpening.
        return encode_jpeg(im.resize((tv_w, tv_h), Image.LANCZOS), quality)
    if ctype == "painting":
        out = prep_painting(im, tv_w, tv_h, sharpen=type_conf.get("sharpen", True),
                            border=type_conf.get("border", "auto"))
    elif ctype == "photo":
        focus = tuple(image_meta.get("focus") or (0.5, 0.5))
        out = prep_photo(im, tv_w, tv_h, focus=focus, autolevel=type_conf.get("autolevel", True))
    else:
        raise ValueError(ctype)
    return encode_jpeg(out, quality)


class PrepCache:
    """Disk cache of prepped JPEGs: <data>/cache/<tv>/<key>.jpg"""

    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir) / "cache"

    def get_or_make(self, tv_key: str, key: str, make) -> bytes:
        p = self.root / tv_key / f"{key}.jpg"
        if p.exists():
            return p.read_bytes()
        data = make()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        return data

    def path(self, tv_key: str, key: str) -> Path:
        return self.root / tv_key / f"{key}.jpg"


def thumbnail(path: str | Path, cache_dir: str | Path, size: int = 480) -> Path:
    """Small JPEG for the web UI, cached by file hash."""
    sha = file_sha(path)[:16]
    out = Path(cache_dir) / "thumbs" / f"{sha}-{size}.jpg"
    if not out.exists():
        im = load_image(path, size)
        im.thumbnail((size, size), Image.LANCZOS)
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out, "JPEG", quality=85)
    return out
