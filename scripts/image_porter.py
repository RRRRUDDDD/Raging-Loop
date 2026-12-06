"""Port PC StreamingAssets/ZH textures into Android APK `assets/` with exact dimension matching."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image


@dataclass
class ImagePortStats:
    copied_exact: int = 0
    resized_or_converted: int = 0


def port_images(zh_streaming_dir: Path, decoded_assets_dir: Path) -> ImagePortStats:
    """Copy and resize localized UI, background, popup, and thumbnail assets into `decoded/assets`.

    Android's OpenGL renderer expects textures to match the exact dimensions and file formats
    of the original APK assets (e.g., UI buttons resized from PC dimensions to Android dimensions,
    and `thumb/albumTmb_06.png` converted to `thumb/albumTmb_06.jpg`).
    """
    stats = ImagePortStats()

    # Map subdirectories in StreamingAssets/ZH -> target subdirectories in Android APK assets/
    dir_mapping = [
        (zh_streaming_dir / "ui", decoded_assets_dir),
        (zh_streaming_dir / "background", decoded_assets_dir / "background"),
        (zh_streaming_dir / "popup", decoded_assets_dir / "popup"),
        (zh_streaming_dir / "thumb", decoded_assets_dir / "thumb"),
    ]

    for src_dir, dst_dir in dir_mapping:
        if not src_dir.is_dir() or not dst_dir.is_dir():
            continue

        # Index existing original APK files in dst_dir by exact name and by stem
        dst_by_name = {p.name.lower(): p for p in dst_dir.iterdir() if p.is_file()}
        dst_by_stem = {p.stem.lower(): p for p in dst_dir.iterdir() if p.is_file()}

        for src_file in sorted(src_dir.iterdir()):
            if not src_file.is_file():
                continue
            if src_file.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                continue

            dst_file = dst_by_name.get(src_file.name.lower()) or dst_by_stem.get(src_file.stem.lower())
            if dst_file is None:
                continue

            same_ext = src_file.suffix.lower() == dst_file.suffix.lower()
            with Image.open(dst_file) as orig_img:
                target_size = orig_img.size
            with Image.open(src_file) as zh_img:
                src_size = zh_img.size

                if same_ext and src_size == target_size:
                    shutil.copy2(src_file, dst_file)
                    stats.copied_exact += 1
                    continue

                if dst_file.suffix.lower() in (".jpg", ".jpeg"):
                    converted = zh_img.convert("RGB")
                    if converted.size != target_size:
                        converted = converted.resize(target_size, Image.Resampling.LANCZOS)
                    converted.save(dst_file, format="JPEG", quality=92, optimize=True)
                else:
                    converted = zh_img.convert("RGBA")
                    if converted.size != target_size:
                        converted = converted.resize(target_size, Image.Resampling.LANCZOS)
                    converted.save(dst_file, format="PNG", optimize=True)
                stats.resized_or_converted += 1

    return stats
