"""Cover art fetching and 1:1 square center-cropping via Pillow."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Optional

import httpx
from PIL import Image, ImageOps


def square_crop_image(
    source: Path | bytes,
    dest_path: Path,
    min_size: int = 800,
    max_size: int = 1600,
) -> Path:
    """Center-crop any rectangular image (e.g. 16:9 YouTube thumbnail) to 1:1 cover.jpg.

    - Preserves native square resolution up to `max_size`.
    - Ensures output is at least `min_size` x `min_size` when source is slightly smaller
      (or keeps native if source is already >= min_size).
    - Always saves clean RGB JPEG as `cover.jpg` for universal Subsonic/Feishin/Substreamer compatibility.
    """
    if isinstance(source, Path):
        img = Image.open(source)
    else:
        img = Image.open(BytesIO(source))

    with img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB",):
            img = img.convert("RGB")

        width, height = img.size
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        cropped = img.crop((left, top, left + side, top + side))

        target_side = side
        if side < min_size:
            target_side = min_size
        elif side > max_size:
            target_side = max_size

        if target_side != side:
            cropped = cropped.resize((target_side, target_side), Image.Resampling.LANCZOS)

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(dest_path, format="JPEG", quality=92, optimize=True)

    return dest_path


def find_existing_cover(folder: Path) -> Optional[Path]:
    """Locate an existing artwork image inside a staging or inbox folder."""
    preferred_names = ("cover", "folder", "front", "album", "artwork", "thumb")
    image_exts = (".jpg", ".jpeg", ".png", ".webp")

    images = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in image_exts and not p.name.startswith(".")
    ]
    if not images:
        return None

    for pref in preferred_names:
        for img in images:
            if img.stem.lower() == pref or img.stem.lower().startswith(pref):
                return img

    # Fall back to largest image file (usually the highest-res cover/thumbnail)
    images.sort(key=lambda p: p.stat().st_size, reverse=True)
    return images[0]


async def prepare_cover_art(
    staging_dir: Path,
    cover_url: str = "",
    min_size: int = 800,
) -> Optional[Path]:
    """Ensure a clean 1:1 `cover.jpg` exists in `staging_dir`."""
    dest = staging_dir / "cover.jpg"

    if cover_url:
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                resp = await client.get(cover_url)
                resp.raise_for_status()
                return square_crop_image(resp.content, dest, min_size=min_size)
        except Exception:
            # Fall back to any local thumbnail downloaded by yt-dlp / inbox
            pass

    existing = find_existing_cover(staging_dir)
    if existing:
        return square_crop_image(existing, dest, min_size=min_size)

    return None
