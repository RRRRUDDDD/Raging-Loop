"""Offline data-pack extraction (via ADB) and APK embedding helpers for `kemco.ragingloop` (v1.1.7).

Embeds the ~520 MB runtime download pack directly inside the APK so users never
need to download data from the server and never waste double storage space
extracting files on first launch:

- `sound/*.ogg` & `voice/*.ogg`: injected into APK `assets/sound/` and `assets/voice/`
  as uncompressed (`ZIP_STORED`) entries, with `sound/` filenames normalized to the exact
  casing expected by `assets/script/sounddef.txt` (critical because Android SD/FUSE is
  case-insensitive while APK ZIP entries are case-sensitive).
- `OP.mp4`, `ED.mp4`, `LOOP.mp4`: staged into `res/raw/{op,ed,loop}.mp4` with `mp4`
  added to `apktool.yml`'s `doNotCompress` list so `VideoView` plays them directly via
  `android.resource://<pkg>/<resId>`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

REQUIRED_VIDEOS = ("OP.mp4", "ED.mp4", "LOOP.mp4")
DEFAULT_REMOTE_DATAPACK_DIR = "/sdcard/Android/data/kemco.ragingloop/files"


@dataclass(frozen=True)
class DataPackStats:
    sound_files: int
    voice_files: int
    extra_voice_files: int
    video_files: int
    case_renamed_sounds: int
    total_bytes: int


def find_adb(explicit: Path | None = None) -> Path:
    """Locate `adb` on PATH or inside standard Android SDK platform-tools."""
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(f"Specified adb not found: {explicit}")
        return explicit

    for cand in ("adb", "adb.exe"):
        found = shutil.which(cand)
        if found:
            return Path(found)

    sdk_candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "AppData/Local/Android/Sdk"),
        str(Path.home() / "Android/Sdk"),
        str(Path.home() / "Library/Android/sdk"),
        "D:/Android/Sdk",
    ]
    for sdk in sdk_candidates:
        if not sdk:
            continue
        for cand in ("adb.exe", "adb"):
            p = Path(sdk) / "platform-tools" / cand
            if p.is_file():
                return p

    raise FileNotFoundError(
        "Could not locate `adb`. Add Android platform-tools to PATH or pass `--adb`."
    )


def pull_datapack_from_adb(
    dst_dir: Path,
    *,
    adb_path: Path | None = None,
    serial: str | None = None,
    remote_dir: str = DEFAULT_REMOTE_DATAPACK_DIR,
) -> Path:
    """Stream-extract the game's downloaded data pack from an ADB-connected device/emulator."""
    adb = find_adb(adb_path)
    dst_dir.mkdir(parents=True, exist_ok=True)

    cmd = [str(adb)]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["exec-out", "tar", "-cf", "-", "-C", remote_dir, "."])

    print(f"[RUN] Streaming data pack from device ({remote_dir}) -> {dst_dir}")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None and proc.stderr is not None

    extracted = 0
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
            for member in tf:
                # Guard against path traversal in tar members
                target = (dst_dir / member.name).resolve()
                if not str(target).startswith(str(dst_dir.resolve())):
                    raise ValueError(f"Unsafe tar member path: {member.name}")
                tf.extract(member, path=dst_dir)
                if member.isfile():
                    extracted += 1
    finally:
        proc.stdout.close()

    stderr_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(
            f"adb tar stream failed (exit {rc}). "
            f"Ensure the device is connected and {remote_dir} exists.\n{stderr_txt}"
        )
    print(f"[OK]   Extracted {extracted} files from ADB device into {dst_dir}")
    validate_datapack_dir(dst_dir)
    return dst_dir


def validate_datapack_dir(datapack_dir: Path) -> tuple[list[Path], list[Path], list[Path]]:
    """Verify required `sound/`, `voice/`, and video files exist in `datapack_dir`."""
    if not datapack_dir.is_dir():
        raise FileNotFoundError(f"Data pack directory not found: {datapack_dir}")

    sound_dir = datapack_dir / "sound"
    voice_dir = datapack_dir / "voice"
    if not sound_dir.is_dir():
        raise FileNotFoundError(f"Missing `sound/` directory in data pack: {sound_dir}")
    if not voice_dir.is_dir():
        raise FileNotFoundError(f"Missing `voice/` directory in data pack: {voice_dir}")

    sounds = sorted(p for p in sound_dir.iterdir() if p.is_file() and p.suffix.lower() == ".ogg")
    voices = sorted(p for p in voice_dir.iterdir() if p.is_file() and p.suffix.lower() == ".ogg")
    if not sounds:
        raise FileNotFoundError(f"No .ogg files found in {sound_dir}")
    if not voices:
        raise FileNotFoundError(f"No .ogg files found in {voice_dir}")

    # Match videos case-insensitively on disk
    root_by_lower = {p.name.lower(): p for p in datapack_dir.iterdir() if p.is_file()}
    videos: list[Path] = []
    for req in REQUIRED_VIDEOS:
        found = root_by_lower.get(req.lower())
        if found is None:
            raise FileNotFoundError(f"Missing required video `{req}` in data pack: {datapack_dir}")
        videos.append(found)

    return sounds, voices, videos


def build_sound_case_map(script_dir: Path) -> dict[str, str]:
    """Read `sounddef.txt` and map lowercased `.ogg` filenames to exact script-expected casing."""
    sounddef = script_dir / "sounddef.txt"
    if not sounddef.is_file():
        return {}
    mapping: dict[str, str] = {}
    for raw_line in sounddef.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(",")
        if len(parts) >= 3:
            expected = f"{parts[2].strip()}.ogg"
            mapping[expected.lower()] = expected
    return mapping


def stage_raw_videos_and_apktool_yml(datapack_dir: Path, decoded_dir: Path) -> int:
    """Copy OP/ED/LOOP videos into `decoded/res/raw/` and add `mp4` to `apktool.yml` `doNotCompress`."""
    _, _, videos = validate_datapack_dir(datapack_dir)

    raw_dir = decoded_dir / "res" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    for src in videos:
        # Android res/raw resource names must be lowercase [a-z0-9_]
        dst = raw_dir / src.name.lower()
        shutil.copy2(src, dst)

    apktool_yml = decoded_dir / "apktool.yml"
    if apktool_yml.is_file():
        yml_text = apktool_yml.read_text(encoding="utf-8")
        if "\n- mp4\n" not in yml_text and not yml_text.endswith("\n- mp4"):
            if "doNotCompress:\n" in yml_text:
                yml_text = yml_text.replace("doNotCompress:\n", "doNotCompress:\n- mp4\n", 1)
            else:
                yml_text = yml_text.rstrip() + "\ndoNotCompress:\n- mp4\n"
            apktool_yml.write_text(yml_text, encoding="utf-8")

    return len(videos)


def inject_audio_assets_into_apk(
    apk_path: Path,
    datapack_dir: Path,
    script_dir: Path,
    *,
    extra_voice_dir: Path | None = None,
) -> DataPackStats:
    """Append `sound/*.ogg` and `voice/*.ogg` into an unsigned APK as uncompressed `ZIP_STORED` assets.

    When `extra_voice_dir` is provided (e.g. extracted PC full-voice `.ogg` cache), any voice
    clip not already present in `datapack/voice/` is also appended to `assets/voice/`.

    Must be run BEFORE `zipalign` and `apksigner` so all uncompressed asset entries are
    4-byte aligned and covered by APK v1/v2/v3 signatures.
    """
    sounds, voices, videos = validate_datapack_dir(datapack_dir)
    sound_case_map = build_sound_case_map(script_dir)

    extra_voices: list[Path] = []
    if extra_voice_dir and extra_voice_dir.is_dir():
        extra_voices = sorted(
            p for p in extra_voice_dir.iterdir() if p.is_file() and p.suffix.lower() == ".ogg"
        )

    renamed = 0
    extra_added = 0
    total_bytes = sum(v.stat().st_size for v in videos)

    with zipfile.ZipFile(apk_path, mode="a", compression=zipfile.ZIP_STORED) as zf:
        existing = set(zf.namelist())

        for src in sounds:
            canonical_name = sound_case_map.get(src.name.lower(), src.name)
            if canonical_name != src.name:
                renamed += 1
            arcname = f"assets/sound/{canonical_name}"
            if arcname not in existing:
                zf.write(src, arcname=arcname, compress_type=zipfile.ZIP_STORED)
                existing.add(arcname)
            total_bytes += src.stat().st_size

        for src in voices:
            arcname = f"assets/voice/{src.name}"
            if arcname not in existing:
                zf.write(src, arcname=arcname, compress_type=zipfile.ZIP_STORED)
                existing.add(arcname)
            total_bytes += src.stat().st_size

        for src in extra_voices:
            arcname = f"assets/voice/{src.name}"
            if arcname not in existing:
                zf.write(src, arcname=arcname, compress_type=zipfile.ZIP_STORED)
                existing.add(arcname)
                extra_added += 1
                total_bytes += src.stat().st_size

    return DataPackStats(
        sound_files=len(sounds),
        voice_files=len(voices) + extra_added,
        extra_voice_files=extra_added,
        video_files=len(videos),
        case_renamed_sounds=renamed,
        total_bytes=total_bytes,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract Raging Loop offline data pack from an ADB-connected Android device/emulator."
    )
    parser.add_argument(
        "--output",
        default="datapack",
        help="Destination directory for extracted data pack (default: datapack)",
    )
    parser.add_argument("--adb", help="Optional path to adb executable")
    parser.add_argument("--serial", help="Optional ADB device serial (e.g. 127.0.0.1:16416)")
    parser.add_argument(
        "--remote-dir",
        default=DEFAULT_REMOTE_DATAPACK_DIR,
        help=f"Remote directory on device (default: {DEFAULT_REMOTE_DATAPACK_DIR})",
    )
    args = parser.parse_args(argv)
    try:
        pull_datapack_from_adb(
            Path(args.output).resolve(),
            adb_path=Path(args.adb).resolve() if args.adb else None,
            serial=args.serial,
            remote_dir=args.remote_dir,
        )
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
