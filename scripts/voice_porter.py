"""Pure-Python lossless PC full-voice extractor and script voice porter for Raging Loop.

Extracts Steam/PC Unity `AudioClip` voice assets (`resources.assets` + `resources.resource`,
stored as FMOD FSB5 Vorbis) and reconstructs standard `.ogg` (Ogg Vorbis) files **losslessly**
without re-encoding or external native libraries:

1. Parses Unity `SerializedFile` v17 `AudioClip` (`class_id == 83`) metadata to obtain each
   clip's offset and size inside `resources.resource`.
2. Reads FMOD's pre-baked Vorbis setup-header lookup table directly from the PC game's
   `UnityPlayer.dll` (supporting both standalone and delta-patched entries, verified via CRC32).
3. Parses Vorbis mode blockflags directly from each setup packet and muxes the raw FSB5
   Vorbis audio packets into standard CRC-verified Ogg Vorbis streams with accurate granule
   positions and sample-length EOS trimming.
"""

from __future__ import annotations

import argparse
import difflib
import re
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

from .script_merger import (
    STORY_SCRIPT_FILES,
    _decode_text,
    _norm_jp,
    _parse_mes_blocks,
)
from .unity_assets import ExtractedUnityResources, extract_unity_resources

# Standard FMOD FSB5 frequency table
_FSB5_FREQS: dict[int, int] = {
    1: 8000,
    2: 11000,
    3: 11025,
    4: 16000,
    5: 22050,
    6: 24000,
    7: 32000,
    8: 44100,
    9: 48000,
}

# Precomputed Ogg CRC32 lookup table (polynomial 0x04C11DB7, MSB-first, non-reflected)
_OGG_CRC_TABLE: list[int] = []
for _i in range(256):
    _r = _i << 24
    for _ in range(8):
        _r = ((_r << 1) ^ 0x04C11DB7) if (_r & 0x80000000) else (_r << 1)
    _OGG_CRC_TABLE.append(_r & 0xFFFFFFFF)

_MES_STA_RE = re.compile(r"^#MesSta\(([^)]*)\)$")


@dataclass(frozen=True)
class AudioClipRef:
    name: str
    channels: int
    frequency: int
    length_sec: float
    offset: int
    size: int


@dataclass(frozen=True)
class VoiceExtractStats:
    total_requested: int
    extracted_new: int
    skipped_existing: int
    missing_clips: int
    total_bytes_written: int


@dataclass
class ScriptVoiceStats:
    files_processed: int = 0
    original_voiced_blocks: int = 0
    ported_new_voices: int = 0
    final_voiced_blocks: int = 0
    referenced_voice_names: set[str] | None = None


def resolve_pc_game_paths(pc_game_dir: Path) -> tuple[Path, Path, Path]:
    """Locate `(resources.assets, resources.resource, UnityPlayer.dll)` from a PC game path."""
    pc_dir = pc_game_dir.resolve()
    if (pc_dir / "resources.resource").is_file():
        data_dir = pc_dir
        game_root = pc_dir.parent
    elif (pc_dir / "ragingloop_Data" / "resources.resource").is_file():
        data_dir = pc_dir / "ragingloop_Data"
        game_root = pc_dir
    else:
        raise FileNotFoundError(
            f"Could not find `resources.resource` under {pc_dir}. "
            "Pass the PC Raging Loop game directory (or its `ragingloop_Data` folder)."
        )

    resources_assets = data_dir / "resources.assets"
    resources_resource = data_dir / "resources.resource"
    if not resources_assets.is_file():
        raise FileNotFoundError(f"Missing `resources.assets` in {data_dir}")

    unity_dll = game_root / "UnityPlayer.dll"
    if not unity_dll.is_file():
        # Also check directly inside data_dir just in case
        alt_dll = data_dir / "UnityPlayer.dll"
        if alt_dll.is_file():
            unity_dll = alt_dll
        else:
            raise FileNotFoundError(
                f"Missing `UnityPlayer.dll` alongside `ragingloop_Data` (checked {unity_dll}). "
                "UnityPlayer.dll is required to read FMOD's pre-baked Vorbis setup headers."
            )

    return resources_assets, resources_resource, unity_dll


def parse_unity_audioclips(resources_assets: Path) -> dict[str, AudioClipRef]:
    """Parse all `AudioClip` (`class_id == 83`) objects backed by `resources.resource`."""
    data = resources_assets.read_bytes()
    if len(data) < 40:
        raise ValueError(f"File too small to be a Unity SerializedFile: {resources_assets}")

    _meta_size, _file_size, version, data_offset = struct.unpack_from(">IIII", data, 0)
    if version != 17:
        raise ValueError(f"Unsupported Unity SerializedFile version {version} (expected 17)")

    pos = data.index(b"\x00", 20) + 1
    pos += 4  # target_platform
    has_type_tree = data[pos]
    pos += 1
    if has_type_tree:
        raise ValueError("TypeTree-enabled resources.assets is not supported by this lightweight parser")

    type_count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    class_ids: list[int] = []
    for _ in range(type_count):
        cid = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        pos += 1 + 2  # is_stripped + script_type_index
        if cid == 114:
            pos += 16  # script_id
        pos += 16  # old_type_hash
        class_ids.append(cid)

    obj_count = struct.unpack_from("<I", data, pos)[0]
    pos += 4

    clips: dict[str, AudioClipRef] = {}
    for _ in range(obj_count):
        pos = (pos + 3) & ~3
        _path_id, byte_start, byte_size, type_id = struct.unpack_from("<qIII", data, pos)
        pos += 20
        if class_ids[type_id] != 83:
            continue

        off = data_offset + byte_start
        nlen = struct.unpack_from("<I", data, off)[0]
        name = data[off + 4 : off + 4 + nlen].decode("utf-8", errors="replace")
        c = off + 4 + ((nlen + 3) & ~3)
        _load_type, channels, freq, _bps = struct.unpack_from("<iiii", data, c)
        length_sec = struct.unpack_from("<f", data, c + 16)[0]

        res_idx = data.find(b"resources.resource", c, off + byte_size)
        if res_idx == -1:
            continue
        rlen = struct.unpack_from("<I", data, res_idx - 4)[0]
        rc = res_idx + ((rlen + 3) & ~3)
        res_off, res_sz = struct.unpack_from("<QQ", data, rc)
        clips[name] = AudioClipRef(
            name=name,
            channels=channels,
            frequency=freq,
            length_sec=length_sec,
            offset=res_off,
            size=res_sz,
        )

    return clips


def _extract_fsb5_vorbis_crc(hdr: bytes) -> int | None:
    """Fast-parse the `VORBISDATA` CRC32 from the first ~256 bytes of an FSB5 blob."""
    if len(hdr) < 68 or hdr[:4] != b"FSB5":
        return None
    ver, _num_samples, sh_size, _name_size, _data_size, mode = struct.unpack_from("<6I", hdr, 4)
    if mode != 15:  # FMOD_SOUND_FORMAT_VORBIS
        return None
    hdr_size = 60 if ver == 1 else 64
    if len(hdr) < hdr_size + 8:
        return None
    s_hdr = struct.unpack_from("<Q", hdr, hdr_size)[0]
    has_next = s_hdr & 1
    mpos = hdr_size + 8
    limit = min(len(hdr), hdr_size + sh_size)
    while has_next and mpos + 4 <= limit:
        chunk = struct.unpack_from("<I", hdr, mpos)[0]
        mpos += 4
        has_next = chunk & 1
        csz = (chunk >> 1) & 0xFFFFFF
        ctype = chunk >> 25
        if ctype == 11 and mpos + 4 <= limit:  # VORBISDATA
            return struct.unpack_from("<I", hdr, mpos)[0]
        mpos += csz
    return None


def load_fmod_vorbis_headers_from_dll(dll_path: Path, needed_crcs: set[int]) -> dict[int, bytes]:
    """Extract exact FMOD Vorbis setup-header packets from `UnityPlayer.dll` (PE32/PE32+)."""
    b = dll_path.read_bytes()
    pe_off = struct.unpack_from("<I", b, 0x3C)[0]
    if b[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise ValueError(f"Not a valid PE binary: {dll_path}")

    num_sec = struct.unpack_from("<H", b, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", b, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", b, opt_off)[0]
    is_64 = magic == 0x20B
    img_base = struct.unpack_from("<Q" if is_64 else "<I", b, opt_off + (24 if is_64 else 28))[0]

    sec_off = opt_off + opt_sz
    sections: list[tuple[int, int, int]] = []
    for i in range(num_sec):
        s = sec_off + i * 40
        _vsize, vaddr, rsz, rptr = struct.unpack_from("<4I", b, s + 8)
        sections.append((vaddr, rptr, rsz))

    def va_to_foff(va: int) -> int | None:
        if va < img_base:
            return None
        rva = va - img_base
        for vaddr, rptr, rsz in sections:
            if vaddr <= rva < vaddr + rsz:
                return rptr + (rva - vaddr)
        return None

    headers: dict[int, bytes] = {}
    for crc in needed_crcs:
        needle = struct.pack("<I", crc)
        start = 0
        while True:
            idx = b.find(needle, start)
            if idx == -1:
                break
            start = idx + 1
            if not is_64:
                # PE32 FMOD table entry (24 bytes):
                #   uint32 ptr_patch, uint32 total_len, uint32 crc32,
                #   uint32 ptr_base, uint32 patch_off, uint32 patch_len
                if idx < 8 or idx + 16 > len(b):
                    continue
                ptr_patch, total_len, got_crc, ptr_base, patch_off, patch_len = struct.unpack_from(
                    "<6I", b, idx - 8
                )
            else:
                # PE32+ FMOD table entry (32 bytes, 8-byte pointers with padding)
                if idx < 16 or idx + 20 > len(b):
                    continue
                ptr_patch, total_len, _pad1, got_crc, _pad2, ptr_base, patch_off, patch_len = (
                    struct.unpack_from("<QIIIIQII", b, idx - 16)
                )

            if got_crc != crc or not (100 <= total_len <= 16384):
                continue
            f_patch = va_to_foff(ptr_patch)
            if f_patch is None:
                continue
            if ptr_base == 0:
                pkt = b[f_patch : f_patch + total_len]
            else:
                f_base = va_to_foff(ptr_base)
                if f_base is None or patch_off + patch_len > total_len:
                    continue
                base = b[f_base : f_base + total_len]
                patch = b[f_patch : f_patch + patch_len]
                pkt = base[:patch_off] + patch + base[patch_off + patch_len :]

            if len(pkt) == total_len and (zlib.crc32(pkt) & 0xFFFFFFFF) == crc:
                headers[crc] = pkt
                break

    missing = needed_crcs - set(headers.keys())
    if missing:
        raise RuntimeError(
            f"Could not resolve {len(missing)} FMOD Vorbis setup header(s) from {dll_path.name}: "
            + ", ".join(f"0x{c:08x}" for c in sorted(missing)[:5])
        )
    return headers


def _ogg_crc(data: bytes) -> int:
    crc = 0
    table = _OGG_CRC_TABLE
    for byte in data:
        crc = ((crc << 8) ^ table[((crc >> 24) ^ byte) & 0xFF]) & 0xFFFFFFFF
    return crc


def _make_ogg_page(
    packets: list[bytes],
    header_type: int,
    granulepos: int,
    serial: int,
    seq: int,
) -> bytes:
    seg_table = bytearray()
    body = bytearray()
    for pkt in packets:
        q, r = divmod(len(pkt), 255)
        if q:
            seg_table.extend(b"\xff" * q)
        seg_table.append(r)
        body.extend(pkt)
    hdr = bytearray(
        struct.pack("<4sBBqIIIB", b"OggS", 0, header_type, granulepos, serial, seq, 0, len(seg_table))
    )
    hdr.extend(seg_table)
    full = bytes(hdr) + bytes(body)
    struct.pack_into("<I", hdr, 22, _ogg_crc(full))
    return bytes(hdr) + bytes(body)


class _BitReader:
    """LSB-first Vorbis bitstream reader (Xiph Vorbis I specification section 2)."""

    __slots__ = ("_data", "pos", "total")

    def __init__(self, data: bytes, byte_offset: int = 0) -> None:
        self._data = data
        self.pos = byte_offset * 8
        self.total = len(data) * 8

    def read(self, count: int) -> int:
        if count == 0:
            return 0
        if self.pos + count > self.total:
            raise ValueError("Unexpected EOF while parsing Vorbis setup packet")
        val = 0
        data = self._data
        base = self.pos
        for i in range(count):
            bp = base + i
            val |= ((data[bp >> 3] >> (bp & 7)) & 1) << i
        self.pos = base + count
        return val

    def skip(self, count: int) -> None:
        if self.pos + count > self.total:
            raise ValueError("Unexpected EOF while skipping Vorbis setup packet bits")
        self.pos += count


def _ilog(x: int) -> int:
    return x.bit_length() if x > 0 else 0


def _lookup1_values(entries: int, dims: int) -> int:
    if entries <= 0 or dims <= 0:
        return 0
    r = int(round(entries ** (1.0 / dims)))
    while (r + 1) ** dims <= entries:
        r += 1
    while r > 0 and r**dims > entries:
        r -= 1
    return r


def _parse_vorbis_mode_blockflags(setup_pkt: bytes, channels: int = 1) -> list[int]:
    """Parse `vorbis_mode_blockflag[]` from a Vorbis I setup header packet (spec section 4.2.4)."""
    if len(setup_pkt) < 8 or setup_pkt[0] != 5 or setup_pkt[1:7] != b"vorbis":
        raise ValueError("Invalid Vorbis setup header packet signature")

    br = _BitReader(setup_pkt, byte_offset=7)

    # 1. Codebooks
    cb_count = br.read(8) + 1
    for _ in range(cb_count):
        if br.read(24) != 0x564342:  # "BCV"
            raise ValueError("Invalid Vorbis codebook sync pattern")
        dims = br.read(16)
        entries = br.read(24)
        ordered = br.read(1)
        if not ordered:
            sparse = br.read(1)
            for _ in range(entries):
                if sparse:
                    if br.read(1):
                        br.skip(5)
                else:
                    br.skip(5)
        else:
            cur_len = br.read(5) + 1
            cur = 0
            while cur < entries:
                if cur_len > 33:
                    raise ValueError("Invalid ordered codebook length in Vorbis setup packet")
                cur += br.read(_ilog(entries - cur))
                cur_len += 1
        lookup_type = br.read(4)
        if lookup_type in (1, 2):
            br.skip(32 + 32)  # min_value, delta_value
            val_bits = br.read(4) + 1
            br.skip(1)  # sequence_p
            lvals = _lookup1_values(entries, dims) if lookup_type == 1 else (entries * dims)
            br.skip(lvals * val_bits)
        elif lookup_type != 0:
            raise ValueError(f"Invalid Vorbis codebook lookup_type={lookup_type}")

    # 2. Time domain transforms (placeholder zeros in Vorbis I)
    time_count = br.read(6) + 1
    for _ in range(time_count):
        if br.read(16) != 0:
            raise ValueError("Non-zero Vorbis time domain transform")

    # 3. Floors
    floor_count = br.read(6) + 1
    for _ in range(floor_count):
        ftype = br.read(16)
        if ftype == 0:
            br.skip(8 + 16 + 16 + 6 + 8)
            num_books = br.read(4) + 1
            br.skip(num_books * 8)
        elif ftype == 1:
            partitions = br.read(5)
            p_classes = [br.read(4) for _ in range(partitions)]
            max_class = max(p_classes, default=-1)
            c_dims: list[int] = []
            for _ in range(max_class + 1):
                c_dims.append(br.read(3) + 1)
                sub = br.read(2)
                if sub:
                    br.skip(8)
                br.skip((1 << sub) * 8)
            br.skip(2)  # floor1_multiplier
            rbits = br.read(4)
            x_count = sum(c_dims[c] for c in p_classes)
            br.skip(x_count * rbits)
        else:
            raise ValueError(f"Unsupported Vorbis floor type={ftype}")

    # 4. Residues
    res_count = br.read(6) + 1
    for _ in range(res_count):
        rtype = br.read(16)
        if rtype not in (0, 1, 2):
            raise ValueError(f"Unsupported Vorbis residue type={rtype}")
        br.skip(24 + 24 + 24)
        classifications = br.read(6) + 1
        br.skip(8)  # classbook
        cascades: list[int] = []
        for _ in range(classifications):
            low = br.read(3)
            high = br.read(5) if br.read(1) else 0
            cascades.append((high << 3) | low)
        for casc in cascades:
            br.skip(casc.bit_count() * 8)

    # 5. Mappings
    map_count = br.read(6) + 1
    for _ in range(map_count):
        if br.read(16) != 0:
            raise ValueError("Unsupported Vorbis mapping type")
        submaps = (br.read(4) + 1) if br.read(1) else 1
        if br.read(1):  # polar channel coupling
            coupling_steps = br.read(8) + 1
            ch_bits = _ilog(channels - 1)
            br.skip(coupling_steps * 2 * ch_bits)
        if br.read(2) != 0:
            raise ValueError("Non-zero Vorbis mapping reserved bits")
        if submaps > 1:
            br.skip(channels * 4)
        br.skip(submaps * (8 + 8 + 8))

    # 6. Modes
    mode_count = br.read(6) + 1
    flags: list[int] = []
    for _ in range(mode_count):
        bf = br.read(1)
        wt = br.read(16)
        tt = br.read(16)
        mp = br.read(8)
        if wt != 0 or tt != 0 or mp >= map_count:
            raise ValueError(f"Invalid Vorbis mode entry (wt={wt}, tt={tt}, map={mp})")
        flags.append(bf)

    if br.read(1) != 1:
        raise ValueError("Missing Vorbis setup packet framing bit")
    rem_bits = br.total - br.pos
    if rem_bits >= 8 or (rem_bits > 0 and br.read(rem_bits) != 0):
        raise ValueError(f"Unexpected trailing bits in Vorbis setup packet (rem={rem_bits})")
    return flags


def _mux_vorbis_ogg_pages(
    id_pkt: bytes,
    comment_pkt: bytes,
    setup_pkt: bytes,
    audio_pkts: list[bytes],
    mode_flags: list[int],
    bs0: int,
    bs1: int,
    num_pcm_samples: int,
    serial: int = 1,
) -> bytes:
    """Mux Vorbis header & audio packets into standard CRC-verified Ogg pages."""
    mode_bits = (len(mode_flags) - 1).bit_length()
    mode_mask = (1 << mode_bits) - 1

    out = bytearray()
    seq = 0
    out.extend(_make_ogg_page([id_pkt], 0x02, 0, serial, seq))
    seq += 1
    out.extend(_make_ogg_page([comment_pkt, setup_pkt], 0x00, 0, serial, seq))
    seq += 1

    gpos = 0
    prev_bs = 0
    prev_gpos = 0
    last_flushed_gpos = 0
    page_pkts: list[bytes] = []
    page_bytes = 0
    page_segs = 0
    last_idx = len(audio_pkts) - 1

    for idx, pkt in enumerate(audio_pkts):
        mode_num = (pkt[0] >> 1) & mode_mask
        bs = bs1 if mode_flags[mode_num] else bs0
        if prev_bs:
            gpos += (prev_bs + bs) // 4
        prev_bs = bs

        pkt_segs = (len(pkt) // 255) + 1
        if page_pkts and (
            page_segs + pkt_segs > 255 or (page_bytes + len(pkt) > 4096 and idx < last_idx)
        ):
            out.extend(_make_ogg_page(page_pkts, 0x00, prev_gpos, serial, seq))
            seq += 1
            last_flushed_gpos = prev_gpos
            page_pkts = []
            page_bytes = 0
            page_segs = 0

        page_pkts.append(pkt)
        page_bytes += len(pkt)
        page_segs += pkt_segs
        prev_gpos = gpos

        if idx == last_idx:
            final_gpos = (
                num_pcm_samples if (last_flushed_gpos <= num_pcm_samples <= gpos) else gpos
            )
            out.extend(_make_ogg_page(page_pkts, 0x04, final_gpos, serial, seq))
            seq += 1

    return bytes(out)


def repair_ogg_stream(
    ogg_bytes: bytes,
    mode_cache: dict[tuple[bytes, int], list[int]] | None = None,
) -> tuple[bytes, bool]:
    """Losslessly remux an Ogg Vorbis stream to recalculate accurate per-page granule positions."""
    i = 0
    total = len(ogg_bytes)
    pkts: list[bytes] = []
    cur = bytearray()
    last_gpos = 0
    serial = 1
    while i < total:
        if ogg_bytes[i : i + 4] != b"OggS":
            raise ValueError(f"Invalid Ogg page magic at offset {i}")
        _ver, _htype, gpos, serial, _seq, _crc, nseg = struct.unpack_from("<BBqIIIB", ogg_bytes, i + 4)
        last_gpos = gpos
        segs = ogg_bytes[i + 27 : i + 27 + nseg]
        off = i + 27 + nseg
        for seg in segs:
            cur.extend(ogg_bytes[off : off + seg])
            off += seg
            if seg < 255:
                pkts.append(bytes(cur))
                cur = bytearray()
        i = off

    if len(pkts) < 4:
        raise ValueError("Ogg Vorbis stream has fewer than 4 packets")

    id_pkt, comment_pkt, setup_pkt = pkts[0], pkts[1], pkts[2]
    channels = id_pkt[11]
    bs_byte = id_pkt[28]
    bs0 = 1 << (bs_byte & 0xF)
    bs1 = 1 << ((bs_byte >> 4) & 0xF)

    cache_key = (setup_pkt, channels)
    mode_flags = mode_cache.get(cache_key) if mode_cache is not None else None
    if mode_flags is None:
        mode_flags = _parse_vorbis_mode_blockflags(setup_pkt, channels)
        if mode_cache is not None:
            mode_cache[cache_key] = mode_flags

    rebuilt = _mux_vorbis_ogg_pages(
        id_pkt,
        comment_pkt,
        setup_pkt,
        pkts[3:],
        mode_flags,
        bs0,
        bs1,
        last_gpos,
        serial=serial,
    )
    return rebuilt, rebuilt != ogg_bytes


def fsb5_to_ogg(
    fsb_bytes: bytes,
    setup_headers: dict[int, bytes],
    mode_cache: dict[tuple[int, int], list[int]],
) -> bytes:
    """Losslessly repack a single-sample FSB5 Vorbis blob into a standard `.ogg` stream."""
    if len(fsb_bytes) < 68 or fsb_bytes[:4] != b"FSB5":
        raise ValueError("Invalid FSB5 header")

    ver, num_samples, sh_size, name_size, data_size, mode = struct.unpack_from("<6I", fsb_bytes, 4)
    if mode != 15 or num_samples != 1:
        raise ValueError(f"Unsupported FSB5 format (mode={mode}, num_samples={num_samples})")

    hdr_size = 60 if ver == 1 else 64
    s_hdr = struct.unpack_from("<Q", fsb_bytes, hdr_size)[0]
    has_next = s_hdr & 1
    freq = _FSB5_FREQS.get((s_hdr >> 1) & 0xF, 44100)
    channels = 2 if ((s_hdr >> 5) & 1) else 1
    data_off = ((s_hdr >> 6) & 0xFFFFFFF) * 16
    num_pcm_samples = (s_hdr >> 34) & 0x3FFFFFFF

    vcrc: int | None = None
    mpos = hdr_size + 8
    limit = hdr_size + sh_size
    while has_next and mpos + 4 <= limit:
        chunk = struct.unpack_from("<I", fsb_bytes, mpos)[0]
        mpos += 4
        has_next = chunk & 1
        csz = (chunk >> 1) & 0xFFFFFF
        ctype = chunk >> 25
        if ctype == 1:  # CHANNELS
            channels = fsb_bytes[mpos]
        elif ctype == 2:  # FREQUENCY
            freq = struct.unpack_from("<I", fsb_bytes, mpos)[0]
        elif ctype == 11:  # VORBISDATA
            vcrc = struct.unpack_from("<I", fsb_bytes, mpos)[0]
        mpos += csz

    if vcrc is None or vcrc not in setup_headers:
        raise ValueError(f"Missing Vorbis setup header for crc32={vcrc}")

    setup_pkt = setup_headers[vcrc]
    cache_key = (vcrc, channels)
    mode_flags = mode_cache.get(cache_key)
    if mode_flags is None:
        mode_flags = _parse_vorbis_mode_blockflags(setup_pkt, channels)
        mode_cache[cache_key] = mode_flags
    bs0, bs1 = 256, 2048

    id_pkt = struct.pack(
        "<B6sIBIiiiBB",
        1,
        b"vorbis",
        0,
        channels,
        freq,
        0,
        0,
        0,
        8 | (11 << 4),
        1,
    )
    vendor = b"RagingLoopPort"
    comment_pkt = struct.pack("<B6sI", 3, b"vorbis", len(vendor)) + vendor + struct.pack("<IB", 0, 1)

    pos = hdr_size + sh_size + name_size + data_off
    end = min(len(fsb_bytes), hdr_size + sh_size + name_size + data_size)
    audio_pkts: list[bytes] = []
    while pos + 2 <= end:
        psz = struct.unpack_from("<H", fsb_bytes, pos)[0]
        pos += 2
        if psz == 0 or pos + psz > end:
            break
        audio_pkts.append(fsb_bytes[pos : pos + psz])
        pos += psz

    if not audio_pkts:
        raise ValueError("No Vorbis audio packets found in FSB5 sample")

    return _mux_vorbis_ogg_pages(
        id_pkt,
        comment_pkt,
        setup_pkt,
        audio_pkts,
        mode_flags,
        bs0,
        bs1,
        num_pcm_samples,
        serial=1,
    )


def collect_script_voice_names(script_dir: Path) -> set[str]:
    """Scan all story scripts in `script_dir` and return all referenced voice clip stems."""
    voices: set[str] = set()
    for fn in STORY_SCRIPT_FILES:
        p = script_dir / fn
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _MES_STA_RE.match(line)
            if m and m.group(1).strip():
                voices.add(m.group(1).split(",", 1)[0].strip())
    return voices


def port_pc_voices_into_decoded_scripts(
    unity_res: ExtractedUnityResources,
    decoded_script_dir: Path,
) -> ScriptVoiceStats:
    """Inject PC `#MesSta(voice, charId)` args into already-localized Chinese scripts (`--from-decoded`)."""
    stats = ScriptVoiceStats(referenced_voice_names=set())
    assert stats.referenced_voice_names is not None

    for fn in STORY_SCRIPT_FILES:
        stem = Path(fn).stem
        dst = decoded_script_dir / fn
        if not dst.is_file() or stem not in unity_res.text_assets_zh:
            continue

        an_lines = dst.read_text(encoding="utf-8", errors="replace").splitlines()
        pc_zh_lines = _decode_text(unity_res.text_assets_zh[stem])

        # Build PC section-local and file-wide lookup of (norm_text -> voice_args)
        by_sec: dict[str, list[tuple[str, str]]] = {}
        file_exact: dict[str, str] = {}
        for sta_idx, _end_idx, lbl, body, _spk in _parse_mes_blocks(pc_zh_lines):
            sta = pc_zh_lines[sta_idx]
            varg = sta[8:-1].strip() if sta.startswith("#MesSta(") and sta.endswith(")") else ""
            nt = _norm_jp("\n".join(body))
            by_sec.setdefault(lbl, []).append((nt, varg))
            if nt and varg and nt not in file_exact:
                file_exact[nt] = varg

        an_blocks = _parse_mes_blocks(an_lines)
        sec_cursors: dict[str, int] = {}
        new_lines = list(an_lines)

        for sta_idx, _end_idx, lbl, body, _spk in an_blocks:
            sta = an_lines[sta_idx]
            an_varg = sta[8:-1].strip() if sta.startswith("#MesSta(") and sta.endswith(")") else ""
            if an_varg:
                stats.original_voiced_blocks += 1
                stats.final_voiced_blocks += 1
                stats.referenced_voice_names.add(an_varg.split(",", 1)[0].strip())
                continue

            nt = _norm_jp("\n".join(body))
            if not nt:
                continue

            matched_varg: str | None = None
            sec_list = by_sec.get(lbl, [])
            cur = sec_cursors.get(lbl, 0)

            # 1. Sequential exact match within section window
            for idx in range(cur, min(len(sec_list), cur + 40)):
                if sec_list[idx][0] == nt:
                    sec_cursors[lbl] = idx + 1
                    matched_varg = sec_list[idx][1]
                    break

            # 2. Local fuzzy match within section window
            if matched_varg is None:
                best_r = 0.0
                best_idx = -1
                for idx in range(cur, min(len(sec_list), cur + 20)):
                    cand = sec_list[idx][0]
                    if not cand:
                        continue
                    r = difflib.SequenceMatcher(None, nt, cand).ratio()
                    if r > best_r:
                        best_r = r
                        best_idx = idx
                if best_r >= 0.72 and best_idx != -1:
                    sec_cursors[lbl] = best_idx + 1
                    matched_varg = sec_list[best_idx][1]

            # 3. File-wide exact match fallback
            if matched_varg is None and nt in file_exact:
                matched_varg = file_exact[nt]

            if matched_varg:
                new_lines[sta_idx] = f"#MesSta({matched_varg})"
                stats.ported_new_voices += 1
                stats.final_voiced_blocks += 1
                stats.referenced_voice_names.add(matched_varg.split(",", 1)[0].strip())

        dst.write_bytes(("\r\n".join(new_lines) + "\r\n").encode("utf-8"))
        stats.files_processed += 1

    return stats


def extract_pc_voices(
    pc_game_dir: Path,
    dst_voice_dir: Path,
    *,
    needed_names: set[str] | None = None,
    existing_voice_dir: Path | None = None,
    overwrite: bool = False,
) -> VoiceExtractStats:
    """Losslessly extract PC voice clips from `resources.resource` into `dst_voice_dir/*.ogg`.

    When `existing_voice_dir` is provided (e.g. Android's `datapack/voice`), clips already
    present there are skipped so only missing PC voice clips are extracted.
    """
    resources_assets, resources_resource, unity_dll = resolve_pc_game_paths(pc_game_dir)
    clips = parse_unity_audioclips(resources_assets)

    if needed_names is None:
        # Default to all voice-pattern clips (`00001_01`, `20001_05`, etc.)
        voice_pat = re.compile(r"^\d{5}_\d{2}$")
        target_names = sorted(name for name in clips if voice_pat.match(name))
    else:
        target_names = sorted(needed_names)

    dst_voice_dir.mkdir(parents=True, exist_ok=True)
    existing_stems: set[str] = set()
    if existing_voice_dir and existing_voice_dir.is_dir():
        existing_stems = {
            p.stem for p in existing_voice_dir.iterdir() if p.is_file() and p.suffix.lower() == ".ogg"
        }

    to_extract: list[AudioClipRef] = []
    skipped = 0
    missing = 0
    for name in target_names:
        if not overwrite and (name in existing_stems or (dst_voice_dir / f"{name}.ogg").is_file()):
            skipped += 1
            continue
        clip = clips.get(name)
        if clip is None:
            missing += 1
            continue
        to_extract.append(clip)

    if not to_extract:
        return VoiceExtractStats(
            total_requested=len(target_names),
            extracted_new=0,
            skipped_existing=skipped,
            missing_clips=missing,
            total_bytes_written=0,
        )

    # Sort by offset in resources.resource for sequential disk I/O
    to_extract.sort(key=lambda c: c.offset)

    # Pass 1: discover all unique VORBISDATA CRC32s needed for this batch
    needed_crcs: set[int] = set()
    with open(resources_resource, "rb") as rf:
        for clip in to_extract:
            rf.seek(clip.offset)
            hdr = rf.read(min(clip.size, 256))
            vcrc = _extract_fsb5_vorbis_crc(hdr)
            if vcrc is not None:
                needed_crcs.add(vcrc)

    setup_headers = load_fmod_vorbis_headers_from_dll(unity_dll, needed_crcs)
    mode_cache: dict[tuple[int, int], list[int]] = {}

    # Pass 2: lossless FSB5 -> Ogg Vorbis reconstruction
    total_written = 0
    extracted = 0
    with open(resources_resource, "rb") as rf:
        for clip in to_extract:
            rf.seek(clip.offset)
            raw_fsb = rf.read(clip.size)
            ogg_bytes = fsb5_to_ogg(raw_fsb, setup_headers, mode_cache)
            out_path = dst_voice_dir / f"{clip.name}.ogg"
            out_path.write_bytes(ogg_bytes)
            total_written += len(ogg_bytes)
            extracted += 1
            if extracted % 2000 == 0:
                print(
                    f"[INFO] Extracted {extracted}/{len(to_extract)} PC voices "
                    f"({total_written / (1024 * 1024):.1f} MB)..."
                )

    return VoiceExtractStats(
        total_requested=len(target_names),
        extracted_new=extracted,
        skipped_existing=skipped,
        missing_clips=missing,
        total_bytes_written=total_written,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Losslessly extract Raging Loop PC FSB5 Vorbis voice clips to standard .ogg files."
    )
    parser.add_argument(
        "--pc-game",
        required=True,
        help="Path to PC Raging Loop directory (containing UnityPlayer.dll and ragingloop_Data/)",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Destination directory for extracted .ogg voice files",
    )
    parser.add_argument(
        "--existing-voice-dir",
        help="Optional existing Android voice/ directory; skips clips already present there",
    )
    parser.add_argument(
        "--script-dir",
        help="Optional decoded/assets/script directory to filter extraction to script-referenced voices",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-extract even if target .ogg already exists",
    )
    args = parser.parse_args(argv)

    needed: set[str] | None = None
    if args.script_dir:
        needed = collect_script_voice_names(Path(args.script_dir).resolve())
        print(f"[INFO] Found {len(needed)} unique voice references in scripts.")

    stats = extract_pc_voices(
        Path(args.pc_game).resolve(),
        Path(args.output).resolve(),
        needed_names=needed,
        existing_voice_dir=Path(args.existing_voice_dir).resolve() if args.existing_voice_dir else None,
        overwrite=args.overwrite,
    )
    print(
        f"[OK]   PC voice extraction complete: {stats.extracted_new} extracted "
        f"({stats.total_bytes_written / (1024 * 1024):.1f} MB), "
        f"{stats.skipped_existing} skipped (already present), {stats.missing_clips} missing."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
