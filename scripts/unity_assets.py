"""Pure-Python extractor for Unity 2018.x SerializedFile (resources.assets).

Extracts:
- Paired JP/ZH TextAsset scripts (class_id == 49)
- Custom remapped Chinese TrueType font from the `neythal-regular` Font asset (class_id == 128)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ExtractedUnityResources:
    text_assets_jp: dict[str, bytes]
    text_assets_zh: dict[str, bytes]
    font_ttf: bytes
    unity_version: str


def _kana_count(raw: bytes) -> int:
    text = raw.decode("utf-8", errors="ignore")
    return sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")


def _align4(pos: int) -> int:
    rem = pos % 4
    return pos if rem == 0 else pos + (4 - rem)


def _extract_ttf_from_font_blob(blob: bytes) -> bytes:
    """Locate the length-prefixed TrueType (sfnt 0x00010000) stream inside a Unity Font object."""
    limit = min(len(blob) - 16, 4096)
    for offset in range(0, limit, 4):
        ttf_len = struct.unpack_from("<I", blob, offset)[0]
        if ttf_len < 65536 or offset + 4 + ttf_len > len(blob):
            continue
        sfnt = blob[offset + 4 : offset + 8]
        if sfnt == b"\x00\x01\x00\x00":
            num_tables = struct.unpack_from(">H", blob, offset + 8)[0]
            if 6 <= num_tables <= 64:
                return blob[offset + 4 : offset + 4 + ttf_len]
    raise ValueError("Could not locate embedded TTF stream inside Unity Font object.")


def extract_unity_resources(resources_assets_path: Path) -> ExtractedUnityResources:
    """Parse a Unity v17 SerializedFile (`resources.assets`) without third-party native libs."""
    data = resources_assets_path.read_bytes()
    if len(data) < 32:
        raise ValueError(f"File too small to be a Unity resources.assets: {resources_assets_path}")

    _meta_size, _file_size, version, data_offset, endian = struct.unpack_from(">IIIIB", data, 0)
    if version != 17 or endian != 0:
        raise ValueError(
            f"Unsupported Unity SerializedFile header (version={version}, endian={endian}). "
            "Expected Unity 2018.3 format (version=17, little-endian)."
        )

    pos = 20  # 17 header bytes + 3 reserved bytes
    ver_end = data.index(b"\x00", pos)
    unity_version = data[pos:ver_end].decode("ascii", errors="replace")
    pos = ver_end + 1

    _target_platform, enable_type_tree = struct.unpack_from("<iB", data, pos)
    pos += 5
    if enable_type_tree:
        raise ValueError("TypeTree-enabled SerializedFile is not supported by this lightweight parser.")

    type_count = struct.unpack_from("<i", data, pos)[0]
    pos += 4
    class_ids: list[int] = []
    for _ in range(type_count):
        class_id, _is_stripped, _script_type_idx = struct.unpack_from("<iBh", data, pos)
        pos += 7
        if class_id == 114:  # MonoBehaviour includes script_id hash
            pos += 16
        pos += 16  # old_type_hash
        class_ids.append(class_id)

    obj_count = struct.unpack_from("<i", data, pos)[0]
    pos += 4

    raw_texts: dict[str, list[bytes]] = {}
    font_blobs: dict[str, bytes] = {}

    for _ in range(obj_count):
        pos = _align4(pos)
        _path_id, byte_start, byte_size, type_idx = struct.unpack_from("<qIIi", data, pos)
        pos += 20

        cid = class_ids[type_idx]
        if cid not in (49, 128):
            continue

        abs_off = data_offset + byte_start
        blob = data[abs_off : abs_off + byte_size]
        name_len = struct.unpack_from("<i", blob, 0)[0]
        name = blob[4 : 4 + name_len].decode("utf-8", errors="replace")

        if cid == 49:  # TextAsset
            p2 = _align4(4 + name_len)
            script_len = struct.unpack_from("<i", blob, p2)[0]
            content = blob[p2 + 4 : p2 + 4 + script_len]
            raw_texts.setdefault(name, []).append(content)
        elif cid == 128:  # Font
            font_blobs[name] = blob

    # Distinguish JP vs ZH TextAssets by Japanese kana frequency
    text_assets_jp: dict[str, bytes] = {}
    text_assets_zh: dict[str, bytes] = {}
    for name, variants in raw_texts.items():
        if len(variants) == 1:
            text_assets_zh[name] = variants[0]
            text_assets_jp[name] = variants[0]
        else:
            ordered = sorted(variants, key=_kana_count)
            text_assets_zh[name] = ordered[0]
            text_assets_jp[name] = ordered[-1]

    # Prefer `neythal-regular` (the custom-mapped Chinese glyph font)
    target_font_blob = font_blobs.get("neythal-regular")
    if target_font_blob is None:
        # Fallback: pick largest embedded font
        if not font_blobs:
            raise ValueError("No Font assets found in resources.assets.")
        target_font_blob = max(font_blobs.values(), key=len)

    font_ttf = _extract_ttf_from_font_blob(target_font_blob)
    return ExtractedUnityResources(
        text_assets_jp=text_assets_jp,
        text_assets_zh=text_assets_zh,
        font_ttf=font_ttf,
        unity_version=unity_version,
    )
