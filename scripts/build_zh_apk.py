#!/usr/bin/env python3
"""End-to-end builder for porting Raging Loop PC Simplified Chinese patch to Android APK.

Usage:
    python -m scripts.build_zh_apk ^
        --apk path/to/ragingloop_1.1.7.apk ^
        --zh-pack path/to/ragingloop_Data ^
        --output build/ragingloop_1.1.7_zh_signed.apk

This repository contains NO game binaries and NO translation-group files.
Users must legally obtain both the Android APK (v1.1.7) and the PC Chinese
localization pack by 【黄泉汉化之宴】 before running this tool.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .datapack_embedder import (
    inject_audio_assets_into_apk,
    pull_datapack_from_adb,
    stage_raw_videos_and_apktool_yml,
    validate_datapack_dir,
)
from .dll_extractor import extract_dll_ui_strings
from .image_porter import port_images
from .script_merger import merge_scripts
from .smali_patcher import (
    _patch_embedded_datapack,
    _patch_option_voice_sliders,
    apply_all_smali_and_res_patches,
)
from .unity_assets import extract_unity_resources
from .voice_porter import (
    collect_script_voice_names,
    extract_pc_voices,
    port_pc_voices_into_decoded_scripts,
    resolve_pc_game_paths,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str], *, desc: str) -> None:
    print(f"[RUN] {desc}: {' '.join(cmd)}")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed (exit {proc.returncode}) during: {desc}")


def _resolve_zh_data_dir(zh_pack: Path) -> Path:
    """Accept either the root translation folder or its `ragingloop_Data` subfolder."""
    if (zh_pack / "resources.assets").is_file():
        return zh_pack
    nested = zh_pack / "ragingloop_Data"
    if (nested / "resources.assets").is_file():
        return nested
    raise FileNotFoundError(
        f"Could not find `resources.assets` under {zh_pack}. "
        "Pass either the PC translation pack folder or its `ragingloop_Data` directory."
    )


def _find_android_build_tool(name: str, explicit: Path | None) -> Path:
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(f"Specified {name} not found: {explicit}")
        return explicit

    # 1. PATH lookup (Windows uses .exe / .bat)
    for cand in (name, f"{name}.exe", f"{name}.bat"):
        found = shutil.which(cand)
        if found:
            return Path(found)

    # 2. Android SDK build-tools lookup
    sdk_candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "AppData/Local/Android/Sdk"),
        str(Path.home() / "Android/Sdk"),
        str(Path.home() / "Library/Android/sdk"),
    ]
    for sdk in sdk_candidates:
        if not sdk:
            continue
        bt_root = Path(sdk) / "build-tools"
        if not bt_root.is_dir():
            continue
        versions = sorted(bt_root.iterdir(), reverse=True)
        for ver_dir in versions:
            for cand in (f"{name}.bat", f"{name}.exe", name):
                p = ver_dir / cand
                if p.is_file():
                    return p

    raise FileNotFoundError(
        f"Could not locate `{name}`. Add Android SDK build-tools to PATH or pass --{name}."
    )


def _find_apktool_cmd(explicit_jar: Path | None) -> list[str]:
    if explicit_jar:
        if not explicit_jar.is_file():
            raise FileNotFoundError(f"apktool.jar not found: {explicit_jar}")
        return ["java", "-jar", str(explicit_jar)]

    local_jar = REPO_ROOT / "tools" / "apktool.jar"
    if local_jar.is_file():
        return ["java", "-jar", str(local_jar)]

    for cand in ("apktool", "apktool.bat"):
        found = shutil.which(cand)
        if found:
            return [found]

    raise FileNotFoundError(
        "Could not locate apktool. Place `apktool.jar` in `tools/`, install `apktool` on PATH, "
        "or pass `--apktool-jar`."
    )


def _find_keytool() -> str:
    for cand in ("keytool", "keytool.exe"):
        found = shutil.which(cand)
        if found:
            return found

    candidates: list[Path] = []
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidates.append(Path(java_home) / "bin" / "keytool.exe")
        candidates.append(Path(java_home) / "bin" / "keytool")

    java_exe = shutil.which("java") or shutil.which("java.exe")
    if java_exe:
        real_bin = Path(java_exe).resolve().parent
        candidates.append(real_bin / "keytool.exe")
        candidates.append(real_bin / "keytool")

    for base in (Path("C:/Program Files/Java"), Path("C:/Program Files/Eclipse Adoptium")):
        if base.is_dir():
            for jdk_dir in sorted(base.iterdir(), reverse=True):
                candidates.append(jdk_dir / "bin" / "keytool.exe")

    for cand_path in candidates:
        if cand_path.is_file():
            return str(cand_path)

    raise FileNotFoundError(
        "Could not locate `keytool` to generate a local signing key. "
        "Add JDK `bin/` to PATH, set JAVA_HOME, or pass `--keystore`."
    )


def _ensure_debug_keystore(keystore_path: Path, alias: str, password: str) -> None:
    if keystore_path.is_file():
        return
    keystore_path.parent.mkdir(parents=True, exist_ok=True)
    keytool = _find_keytool()
    _run(
        [
            keytool,
            "-genkeypair",
            "-v",
            "-keystore",
            str(keystore_path),
            "-storepass",
            password,
            "-keypass",
            password,
            "-alias",
            alias,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=RagingLoopPort, OU=Community, O=RagingLoop, L=Unknown, ST=Unknown, C=CN",
        ],
        desc="Generate ephemeral local signing keystore",
    )


def build_apk(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir).resolve()
    decoded_dir = work_dir / "decoded"
    work_dir.mkdir(parents=True, exist_ok=True)

    # Optional offline data pack (either pre-extracted directory or pulled live via ADB)
    datapack_dir: Path | None = None
    if args.pull_adb:
        datapack_dir = Path(args.data_pack).resolve() if args.data_pack else (work_dir / "datapack")
        pull_datapack_from_adb(
            datapack_dir,
            adb_path=Path(args.adb).resolve() if args.adb else None,
            serial=args.adb_serial,
        )
    elif args.data_pack:
        datapack_dir = Path(args.data_pack).resolve()
        validate_datapack_dir(datapack_dir)

    # Optional PC full-voice porting source
    pc_game_dir: Path | None = Path(args.pc_game).resolve() if args.pc_game else None
    pc_voice_cache: Path | None = None
    if pc_game_dir is not None:
        resolve_pc_game_paths(pc_game_dir)  # fail fast if UnityPlayer.dll or resources.resource missing
        pc_voice_cache = (
            Path(args.pc_voice_cache).resolve()
            if args.pc_voice_cache
            else (work_dir / "pc_voice_ogg")
        )
        if datapack_dir is None:
            print(
                "[WARN] `--pc-game` was specified without `--data-pack` or `--pull-adb`: "
                "scripts & volume sliders will be patched and PC voices extracted to cache, "
                "but online-download mode only fetches stock Android voices from KEMCO's server. "
                "Pass `--data-pack` to embed all PC voices directly inside an offline APK."
            )

    apktool_cmd = _find_apktool_cmd(Path(args.apktool_jar).resolve() if args.apktool_jar else None)

    if args.from_decoded:
        src_decoded = Path(args.from_decoded).resolve()
        if not src_decoded.is_dir():
            raise FileNotFoundError(f"Decoded directory not found: {src_decoded}")
        if src_decoded != decoded_dir:
            if decoded_dir.exists():
                shutil.rmtree(decoded_dir)
            print(f"[INFO] Copying pre-patched decoded tree: {src_decoded} -> {decoded_dir}")
            shutil.copytree(src_decoded, decoded_dir)
        if pc_game_dir is not None:
            zh_assets = (
                _resolve_zh_data_dir(Path(args.zh_pack).resolve()) / "resources.assets"
                if args.zh_pack
                else resolve_pc_game_paths(pc_game_dir)[0]
            )
            print(f"[INFO] Loading PC ZH scripts from {zh_assets} for full-voice alignment...")
            pc_unity_res = extract_unity_resources(zh_assets)
            v_stats = port_pc_voices_into_decoded_scripts(
                pc_unity_res, decoded_dir / "assets" / "script"
            )
            print(
                f"[OK]   Ported PC voice triggers across {v_stats.files_processed} scripts: "
                f"{v_stats.original_voiced_blocks} original + {v_stats.ported_new_voices} ported "
                f"= {v_stats.final_voiced_blocks} voiced lines"
            )
            print("[INFO] Patching OptionModel.smali character voice sliders (IDs 0 & 20-26)...")
            _patch_option_voice_sliders(decoded_dir / "smali")
            print("[OK]   OptionModel voice sliders updated.")
        if datapack_dir is not None:
            print("[INFO] Applying embedded data pack smali patches...")
            _patch_embedded_datapack(decoded_dir / "smali")
            print(f"[INFO] Staging offline videos (res/raw/*.mp4) from: {datapack_dir}")
            vid_count = stage_raw_videos_and_apktool_yml(datapack_dir, decoded_dir)
            print(f"[OK]   Staged {vid_count} uncompressed video(s) into res/raw/ and updated apktool.yml.")
    else:
        if not args.apk or not args.zh_pack:
            raise ValueError("`--apk` and `--zh-pack` are required unless `--from-decoded` is specified.")

        apk_path = Path(args.apk).resolve()
        if not apk_path.is_file():
            raise FileNotFoundError(f"Input APK not found: {apk_path}")

        zh_data_dir = _resolve_zh_data_dir(Path(args.zh_pack).resolve())
        resources_assets = zh_data_dir / "resources.assets"
        assembly_dll = zh_data_dir / "Managed" / "Assembly-CSharp.dll"
        streaming_zh = zh_data_dir / "StreamingAssets" / "ZH"

        for req_p in (resources_assets, assembly_dll, streaming_zh):
            if not req_p.exists():
                raise FileNotFoundError(f"Missing required PC translation pack component: {req_p}")

        # Step 1: Unpack original APK
        if not args.skip_decode or not decoded_dir.is_dir():
            _run([*apktool_cmd, "d", "-f", str(apk_path), "-o", str(decoded_dir)], desc="Decode input APK")
        else:
            print(f"[SKIP] Reusing existing decoded directory: {decoded_dir}")

        # Step 2: Extract Unity resources.assets (JP/ZH TextAssets + custom Chinese TTF)
        print(f"[INFO] Parsing Unity resources.assets: {resources_assets}")
        unity_res = extract_unity_resources(resources_assets)
        print(
            f"[OK]   Unity {unity_res.unity_version} | "
            f"{len(unity_res.text_assets_zh)} TextAssets | "
            f"TTF font: {len(unity_res.font_ttf):,} bytes"
        )
        font_dst = decoded_dir / "assets" / "RagingLoopChinese.ttf"
        font_dst.write_bytes(unity_res.font_ttf)

        # Step 3: Extract PC-translated UI strings from Assembly-CSharp.dll
        print(f"[INFO] Extracting UI strings from Assembly-CSharp.dll: {assembly_dll}")
        dll_ui = extract_dll_ui_strings(assembly_dll)
        print(
            f"[OK]   Extracted {len(dll_ui.chart_labels)} chart labels, "
            f"{len(dll_ui.bad_hints)} bad hints, {len(dll_ui.extra_titles)} extra episodes"
        )

        # Step 4: Merge scripts onto Android command skeletons
        print("[INFO] Merging localized scripts onto Android command skeletons...")
        s_stats = merge_scripts(
            unity_res,
            decoded_dir / "assets" / "script",
            port_pc_voices=pc_game_dir is not None,
        )
        coverage = (
            100.0 * s_stats.matched_dialogue_blocks / s_stats.total_dialogue_blocks
            if s_stats.total_dialogue_blocks
            else 0.0
        )
        voice_summary = (
            f" | Voices: {s_stats.original_voiced_blocks} + {s_stats.ported_voice_blocks} ported = {s_stats.final_voiced_blocks}"
            if pc_game_dir is not None
            else ""
        )
        print(
            f"[OK]   Tables: {s_stats.table_files_written} | Stories: {s_stats.story_files_written} | "
            f"Dialogue blocks: {s_stats.matched_dialogue_blocks}/{s_stats.total_dialogue_blocks} "
            f"({coverage:.2f}% matched){voice_summary}"
        )

        # Step 5: Port & resize textures from StreamingAssets/ZH
        print(f"[INFO] Porting localized images from: {streaming_zh}")
        i_stats = port_images(streaming_zh, decoded_dir / "assets")
        print(
            f"[OK]   Images ported: {i_stats.copied_exact} copied verbatim, "
            f"{i_stats.resized_or_converted} resized/converted to Android dimensions, "
            f"{i_stats.synthesized_android_ui} Android-only Settings UI synthesized"
        )

        # Step 6: Apply smali & Android XML patches
        print("[INFO] Applying smali & Android resource patches...")
        apply_all_smali_and_res_patches(
            decoded_dir,
            dll_ui,
            include_support_page=not args.no_support_page,
            support_html_src=REPO_ROOT / "assets" / "support_author.html",
            embed_datapack=datapack_dir is not None,
            port_pc_voices=pc_game_dir is not None,
        )
        print("[OK]   Smali & strings.xml patches applied.")

        if datapack_dir is not None:
            print(f"[INFO] Staging offline videos (res/raw/*.mp4) from: {datapack_dir}")
            vid_count = stage_raw_videos_and_apktool_yml(datapack_dir, decoded_dir)
            print(f"[OK]   Staged {vid_count} uncompressed video(s) into res/raw/ and updated apktool.yml.")

    # Step 6b: Losslessly extract missing PC voices to cache directory
    if pc_game_dir is not None and pc_voice_cache is not None:
        needed_voices = collect_script_voice_names(decoded_dir / "assets" / "script")
        print(
            f"[INFO] Extracting missing PC full-voice clips ({len(needed_voices)} unique in scripts) "
            f"from {pc_game_dir} -> {pc_voice_cache}"
        )
        ex_stats = extract_pc_voices(
            pc_game_dir,
            pc_voice_cache,
            needed_names=needed_voices,
            existing_voice_dir=(datapack_dir / "voice") if datapack_dir else None,
        )
        print(
            f"[OK]   PC voice extraction: {ex_stats.extracted_new} newly extracted "
            f"({ex_stats.total_bytes_written / (1024 * 1024):.1f} MB), "
            f"{ex_stats.skipped_existing} already present, {ex_stats.missing_clips} missing in PC assets"
        )

    if args.patch_only:
        print(f"[DONE] Patch-only mode complete. Inspect patched project at: {decoded_dir}")
        if datapack_dir is not None:
            print(
                "[NOTE] Audio assets (sound/*.ogg, voice/*.ogg) are injected directly into the APK "
                "after `apktool b`; omit `--patch-only` to build the full offline APK."
            )
        return

    # Step 7: Rebuild, (optional) inject audio assets, zipalign, and sign APK
    out_apk = Path(args.output).resolve()
    out_apk.parent.mkdir(parents=True, exist_ok=True)
    unsigned_apk = work_dir / "unsigned.apk"
    aligned_apk = work_dir / "aligned.apk"

    _run([*apktool_cmd, "b", str(decoded_dir), "-o", str(unsigned_apk)], desc="Rebuild APK via apktool")

    if datapack_dir is not None:
        print(f"[INFO] Injecting uncompressed audio assets (sound/ + voice/) into {unsigned_apk.name}...")
        dp_stats = inject_audio_assets_into_apk(
            unsigned_apk,
            datapack_dir,
            decoded_dir / "assets" / "script",
            extra_voice_dir=pc_voice_cache,
        )
        extra_note = f" (incl. {dp_stats.extra_voice_files} PC full voices)" if dp_stats.extra_voice_files else ""
        print(
            f"[OK]   Embedded data pack: {dp_stats.sound_files} sound + {dp_stats.voice_files} voice{extra_note} "
            f"+ {dp_stats.video_files} videos ({dp_stats.total_bytes / (1024 * 1024):.1f} MB, "
            f"{dp_stats.case_renamed_sounds} sound filenames case-normalized)"
        )

    zipalign = _find_android_build_tool(
        "zipalign", Path(args.zipalign).resolve() if args.zipalign else None
    )
    apksigner = _find_android_build_tool(
        "apksigner", Path(args.apksigner).resolve() if args.apksigner else None
    )

    _run([str(zipalign), "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)], desc="Zipalign APK")

    keystore = Path(args.keystore).resolve() if args.keystore else (work_dir / "local_debug.jks")
    _ensure_debug_keystore(keystore, args.key_alias, args.keystore_pass)

    _run(
        [
            str(apksigner),
            "sign",
            "--ks",
            str(keystore),
            "--ks-key-alias",
            args.key_alias,
            "--ks-pass",
            f"pass:{args.keystore_pass}",
            "--key-pass",
            f"pass:{args.key_pass or args.keystore_pass}",
            "--out",
            str(out_apk),
            str(aligned_apk),
        ],
        desc="Sign APK via apksigner",
    )
    print(f"\n[SUCCESS] Signed Chinese APK built at: {out_apk}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Port Raging Loop (kemco.ragingloop 1.1.7) PC Simplified Chinese patch to Android APK."
    )
    parser.add_argument("--apk", help="Path to original Android APK (kemco.ragingloop 1.1.7)")
    parser.add_argument(
        "--zh-pack",
        help="Path to PC Simplified Chinese patch directory (or its ragingloop_Data subdirectory)",
    )
    parser.add_argument(
        "--from-decoded",
        help="Reuse an existing pre-patched decoded/ directory instead of re-porting from --apk/--zh-pack",
    )
    parser.add_argument(
        "--output",
        default="build/ragingloop_1.1.7_zh_signed.apk",
        help="Output signed APK path (default: build/ragingloop_1.1.7_zh_signed.apk)",
    )
    parser.add_argument(
        "--work-dir",
        default="work",
        help="Temporary working directory for decoding & intermediate APKs (default: work)",
    )
    parser.add_argument("--apktool-jar", help="Optional path to apktool.jar")
    parser.add_argument("--zipalign", help="Optional path to Android SDK zipalign")
    parser.add_argument("--apksigner", help="Optional path to Android SDK apksigner")
    parser.add_argument("--keystore", help="Optional .jks/.keystore signing file (auto-generated if omitted)")
    parser.add_argument("--key-alias", default="ragingloop", help="Keystore alias (default: ragingloop)")
    parser.add_argument("--keystore-pass", default="android", help="Keystore password (default: android)")
    parser.add_argument("--key-pass", help="Key password (defaults to --keystore-pass)")
    parser.add_argument(
        "--no-support-page",
        action="store_true",
        help="Skip replacing ConsentActivity with the offline local support_author.html page",
    )
    parser.add_argument(
        "--skip-decode",
        action="store_true",
        help="Reuse existing <work-dir>/decoded without re-running apktool decode",
    )
    parser.add_argument(
        "--data-pack",
        help=(
            "Optional offline data pack directory (containing sound/, voice/, OP.mp4, ED.mp4, LOOP.mp4) "
            "to embed directly inside the APK so no runtime server download is required"
        ),
    )
    parser.add_argument(
        "--pull-adb",
        action="store_true",
        help="Stream-extract the data pack from an ADB-connected device/emulator before embedding",
    )
    parser.add_argument("--adb", help="Optional path to adb executable (used with --pull-adb)")
    parser.add_argument("--adb-serial", help="Optional ADB device serial (used with --pull-adb)")
    parser.add_argument(
        "--pc-game",
        help=(
            "Optional path to Steam/PC Raging Loop installation (containing UnityPlayer.dll and "
            "ragingloop_Data/resources.resource) to port full voice lines & lossless Ogg audio"
        ),
    )
    parser.add_argument(
        "--pc-voice-cache",
        help=(
            "Optional cache directory for extracted PC voice .ogg files "
            "(default: <work-dir>/pc_voice_ogg)"
        ),
    )
    parser.add_argument(
        "--patch-only",
        action="store_true",
        help="Stop after patching <work-dir>/decoded (do not rebuild/sign APK)",
    )
    return parser.parse_args(argv)


def main() -> int:
    try:
        build_apk(parse_args())
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
