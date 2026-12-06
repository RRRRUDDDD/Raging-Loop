"""Port PC StreamingAssets/ZH textures into Android APK `assets/` with exact dimension matching,
and synthesize localized Simplified Chinese sprites for Android-only Settings UI assets.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Android-only Settings (`OptionModel`) label sprites missing from PC `StreamingAssets/ZH/ui/`
ANDROID_ONLY_OPTION_LABELS: dict[str, str] = {
    "opt_sou_l16.png": "注音程度",        # ルビレベル (少 / 多)
    "opt_sys_l09.png": "按钮位置",        # ボタン配置 (上 / 下)
    "opt_sys_l13.png": "画质",            # 画質 (高 / 低)
    "opt_sys_l15.png": "振动",            # 振動 (ON / OFF)
    "opt_sys_l19.png": "隐私政策",        # プライバシーポリシー
    "opt_sys_l30.png": "协议与同意事项",  # 規約等同意事項
}

# Android-only Settings glossy action buttons missing from PC `StreamingAssets/ZH/ui/`
ANDROID_ONLY_OPTION_BUTTONS: list[tuple[str, str, bool]] = [
    ("b10_f_on.png", "详细", True),    # 詳細 (active glossy blue)
    ("b10_f_off.png", "详细", False),  # 詳細 (idle deep royal blue)
]


@dataclass
class ImagePortStats:
    copied_exact: int = 0
    resized_or_converted: int = 0
    synthesized_android_ui: int = 0


def _load_cjk_serif_font(size: int, weight: int = 850) -> tuple[ImageFont.FreeTypeFont, bool]:
    """Load a bold/heavy Simplified Chinese serif font from system font directories.

    Returns `(font, needs_faux_bold)` where `needs_faux_bold` is True only if the
    fallback font lacks a bold/heavy weight variant.
    """
    font_dirs = [
        Path("C:/Windows/Fonts"),
        Path("/System/Library/Fonts"),
        Path("/Library/Fonts"),
        Path.home() / "Library/Fonts",
        Path("/usr/share/fonts"),
        Path.home() / ".local/share/fonts",
    ]
    # Ordered by visual fidelity against the PC Chinese patch's bold Songti UI style
    candidates: list[tuple[str, bool, bool]] = [
        # (filename, supports_vf_weight, is_already_heavy)
        ("NotoSerifSC-VF.ttf", True, True),
        ("Source Han Serif SC Heavy (TrueType).ttf", False, True),
        ("SourceHanSerifSC-Heavy.otf", False, True),
        ("SourceHanSerifCN-Heavy.otf", False, True),
        ("NotoSerifCJKsc-Black.otf", False, True),
        ("NotoSerifCJKsc-Bold.otf", False, True),
        ("SourceHanSerifSC-Bold.otf", False, True),
        ("SourceHanSerifCN-Bold.otf", False, True),
        ("NotoSerifSC-Bold.otf", False, True),
        ("NotoSerifSC-Bold.ttf", False, True),
        ("STZHONGS.TTF", False, False),
        ("STSONG.TTF", False, False),
        ("Songti.ttc", False, False),
        ("simsun.ttc", False, False),
        ("Noto Sans SC Bold (TrueType).otf", False, True),
        ("msyhbd.ttc", False, True),
    ]

    for fname, is_vf, is_heavy in candidates:
        for fdir in font_dirs:
            if not fdir.is_dir():
                continue
            direct = fdir / fname
            found = direct if direct.is_file() else next(fdir.rglob(fname), None)
            if found is None:
                continue
            try:
                font = ImageFont.truetype(str(found), size)
            except OSError:
                continue
            if is_vf:
                try:
                    font.set_variation_by_axes([weight])
                except Exception:
                    pass
            return font, (not is_heavy)

    raise RuntimeError(
        "Could not locate a Simplified Chinese serif font on this system to render "
        "Android-only Settings UI textures (tried NotoSerifSC / SourceHanSerif / STSONG / SimSun)."
    )


def _render_option_label(text: str, size: tuple[int, int]) -> Image.Image:
    """Render a transparent 340x50 Settings label matching `StreamingAssets/ZH/ui/opt_sys_l*.png`."""
    w, h = size
    x_pad = 9
    cur_fs = 35
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    font, faux_bold = _load_cjk_serif_font(cur_fs, weight=850)
    bbox = dummy.textbbox((0, 0), text, font=font)
    while (bbox[2] - bbox[0]) > (w - x_pad - 8) and cur_fs > 20:
        cur_fs -= 1
        font, faux_bold = _load_cjk_serif_font(cur_fs, weight=850)
        bbox = dummy.textbbox((0, 0), text, font=font)

    th = bbox[3] - bbox[1]
    tx = x_pad - bbox[0]
    ty = round((h - 2 - th) / 2) - bbox[1]

    # Soft dark drop shadow matching PC ZH opt_sys_l* sprites
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.text(
        (tx + 2, ty + 2),
        text,
        font=font,
        fill=(0, 0, 0, 175),
        stroke_width=1 if faux_bold else 0,
        stroke_fill=(0, 0, 0, 175),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=1.2))

    # Crisp white serif foreground
    fg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    fd.text(
        (tx, ty),
        text,
        font=font,
        fill=(255, 255, 255, 255),
        stroke_width=1 if faux_bold else 0,
        stroke_fill=(255, 255, 255, 255),
    )

    return Image.alpha_composite(shadow, fg)


def _localize_glossy_button(orig_path: Path, text: str, *, is_on: bool) -> Image.Image:
    """Erase the Japanese label from a right-aligned 320x80 `b10_f_*` button and render ZH text."""
    base = Image.open(orig_path).convert("RGBA")
    w, h = base.size

    # Column x=115 lies inside the glossy button plate but outside both rounded borders and text.
    # Tiling that 1px vertical gradient column across x=130..275 erases `詳細` with zero seam.
    if w == 320 and h == 80:
        clean_col = base.crop((115, 0, 116, h))
        patch = clean_col.resize((145, h), Image.Resampling.NEAREST)
        base.paste(patch, (130, 0))

    font, faux_bold = _load_cjk_serif_font(45, weight=900)
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    ch_bboxes = [dummy.textbbox((0, 0), ch, font=font) for ch in text]
    ch_widths = [b[2] - b[0] for b in ch_bboxes]
    spacing = 4 if len(text) == 2 else 0
    total_w = sum(ch_widths) + spacing * max(0, len(text) - 1)
    y_min = min(b[1] for b in ch_bboxes)
    y_max = max(b[3] for b in ch_bboxes)
    th = y_max - y_min

    # Match `b10_e_on` / `b10_e_off` ("执行") centering inside the right-aligned button plate
    cx = round(w * 198.5 / 320.0)
    cy = round(h * 40.5 / 80.0)
    start_x = round(cx - total_w / 2)
    ty = round(cy - th / 2) - y_min

    glow_color = (18, 44, 112, 230) if is_on else (8, 22, 74, 215)
    shadow_color = (8, 20, 62, 200) if is_on else (4, 12, 40, 195)

    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    gd = ImageDraw.Draw(glow)
    fd = ImageDraw.Draw(fg)

    cur_x = start_x
    for ch, b, cw in zip(text, ch_bboxes, ch_widths):
        dx = cur_x - b[0]
        sd.text((dx + 1, ty + 2), ch, font=font, fill=shadow_color, stroke_width=2, stroke_fill=shadow_color)
        gd.text((dx, ty), ch, font=font, fill=glow_color, stroke_width=2, stroke_fill=glow_color)
        fd.text(
            (dx, ty),
            ch,
            font=font,
            fill=(255, 255, 255, 255),
            stroke_width=1 if faux_bold else 0,
            stroke_fill=(255, 255, 255, 255),
        )
        cur_x += cw + spacing

    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=1.6))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=1.8))

    out = Image.alpha_composite(base, shadow)
    out = Image.alpha_composite(out, glow)
    out = Image.alpha_composite(out, fg)
    return out


def localize_android_only_option_images(decoded_assets_dir: Path) -> int:
    """Synthesize Simplified Chinese textures for Android-only Settings items absent in PC ZH."""
    count = 0
    for filename, zh_text in ANDROID_ONLY_OPTION_LABELS.items():
        dst = decoded_assets_dir / filename
        if not dst.is_file():
            continue
        with Image.open(dst) as orig_img:
            target_size = orig_img.size
        rendered = _render_option_label(zh_text, target_size)
        rendered.save(dst, format="PNG", optimize=True)
        count += 1

    for filename, zh_text, is_on in ANDROID_ONLY_OPTION_BUTTONS:
        dst = decoded_assets_dir / filename
        if not dst.is_file():
            continue
        rendered = _localize_glossy_button(dst, zh_text, is_on=is_on)
        rendered.save(dst, format="PNG", optimize=True)
        count += 1

    return count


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

    stats.synthesized_android_ui = localize_android_only_option_images(decoded_assets_dir)
    return stats
