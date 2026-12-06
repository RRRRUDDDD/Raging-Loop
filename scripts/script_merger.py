"""Skeleton-preserving script merger: ports PC ZH TextAssets onto Android APK scripts.

Android's `kemco.ragingloop` engine does not support several Steam/PC-only script
commands (such as `#Trophy`, `#SoundEffect`, `#SpriteStudioOn/Off`, and 2-argument
`#WipeIn/#WipeOut`). Rather than overwriting Android scripts with raw PC scripts,
this module preserves every Android engine command verbatim and replaces only
dialogue blocks, labels, speaker names, jump targets, and choice strings using
the parallel `(PC_JP, PC_ZH)` TextAssets extracted from `resources.assets`.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from .unity_assets import ExtractedUnityResources

RUBY_RE = re.compile(r"%rbs([^{%]+)\{[^}]*\}%rbe")
TAG_RE = re.compile(r"%[a-zA-Z0-9]+|@[ns]")
WS_RE = re.compile(r"[\s\u3000\r\n]+")

TABLE_TEXT_FILES = [
    *(f"C0{i}_01.csv" for i in range(8)),
    *(f"Clist0{i}.txt" for i in range(8)),
    "keylist.txt",
    "credit.txt",
]

STORY_SCRIPT_FILES = [
    "scenario01_start.txt",
    "scenario02_victim.txt",
    "scenario03_chiemi.txt",
    "scenario04_immigrate.txt",
    "scenario05_rikako.txt",
    "scenario06_haru.txt",
    "scenario07_last.txt",
    "scenario08_bad.txt",
    "extra01_haruchie.txt",
    "extra02_kiyorika.txt",
    "extra03_hisayasu.txt",
    "extra04_chikaharu.txt",
    "extra05_mitsuji.txt",
    "gameover.txt",
]


@dataclass
class ScriptMergeStats:
    table_files_written: int = 0
    story_files_written: int = 0
    total_dialogue_blocks: int = 0
    matched_dialogue_blocks: int = 0
    unmatched_dialogue_blocks: int = 0
    original_voiced_blocks: int = 0
    ported_voice_blocks: int = 0
    final_voiced_blocks: int = 0


def _strip_ruby(text: str) -> str:
    return RUBY_RE.sub(r"\1", text)


def _norm_jp(text: str) -> str:
    """Normalize Japanese dialogue text for resilient cross-platform alignment."""
    s = _strip_ruby(text)
    s = TAG_RE.sub("", s)
    s = s.replace("──", "——").replace("─", "—").replace("…", "...")
    s = WS_RE.sub("", s)
    return s


def _decode_text(raw: bytes, encoding: str = "utf-8-sig") -> list[str]:
    return raw.decode(encoding, errors="replace").splitlines()


def _parse_mes_blocks(lines: list[str]) -> list[tuple[int, int, str, list[str], str]]:
    """Return list of `(sta_idx, end_idx, label, body_lines, speaker)` for every `#MesSta` block.

    Safely terminates a block if another `#MesSta(` is encountered before `#MesEnd(`
    (handles rare unclosed `#MesSta()` lines in original KEMCO Android scripts).
    """
    blocks: list[tuple[int, int, str, list[str], str]] = []
    cur_label = ""
    cur_speaker = ""
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if line.startswith("#L(") and line.endswith(")"):
            cur_label = line[3:-1]
        elif line.startswith("#MesName(") and line.endswith(")"):
            cur_speaker = line[9:-1]
        elif line.startswith("#MesSta("):
            j = i + 1
            body: list[str] = []
            while j < n:
                nxt = lines[j]
                if nxt.startswith("#MesEnd("):
                    break
                if nxt.startswith("#"):
                    # Unclosed #MesSta() followed immediately by engine commands
                    break
                body.append(nxt)
                j += 1
            blocks.append((i, j, cur_label, body, cur_speaker))
            i = j + 1 if (j < n and lines[j].startswith("#MesEnd(")) else j
            continue
        i += 1
    return blocks


def _parse_select_args(line: str) -> tuple[str, list[str]] | None:
    if line.startswith("#Select(") and line.endswith(")"):
        return "#Select", line[8:-1].split(",")
    if line.startswith("#SelectLimited(") and line.endswith(")"):
        return "#SelectLimited", line[15:-1].split(",")
    return None


def _build_global_maps(
    unity_res: ExtractedUnityResources,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """Build cross-file JP -> ZH lookup tables for labels, speakers, choices, and dialogue."""
    label_map: dict[str, str] = {}
    speaker_map: dict[str, str] = {}
    choice_map: dict[str, str] = {}
    dialogue_map: dict[str, str] = {}

    # 1. Extract label pairs from Clist00..07 and C00_01..C07_01
    for i in range(8):
        cl = f"Clist0{i}"
        if cl in unity_res.text_assets_jp and cl in unity_res.text_assets_zh:
            jp_l = _decode_text(unity_res.text_assets_jp[cl])
            zh_l = _decode_text(unity_res.text_assets_zh[cl])
            for jl, zl in zip(jp_l, zh_l):
                jp_parts = jl.split("\t")
                zh_parts = zl.split("\t")
                if len(jp_parts) >= 2 and len(zh_parts) >= 2:
                    label_map[jp_parts[1].strip()] = zh_parts[1].strip()

        csv = f"C0{i}_01"
        if csv in unity_res.text_assets_jp and csv in unity_res.text_assets_zh:
            jp_l = _decode_text(unity_res.text_assets_jp[csv])
            zh_l = _decode_text(unity_res.text_assets_zh[csv])
            for jl, zl in zip(jp_l, zh_l):
                for jc, zc in zip(jl.split(","), zl.split(",")):
                    jp_f = jc.split("|")
                    zh_f = zc.split("|")
                    if len(jp_f) >= 3 and len(zh_f) >= 3:
                        if jp_f[2] and zh_f[2]:
                            label_map[jp_f[2]] = zh_f[2]

    # 2. Extract parallel pairs from all paired story scripts
    for fn in STORY_SCRIPT_FILES:
        stem = Path(fn).stem
        if stem not in unity_res.text_assets_jp or stem not in unity_res.text_assets_zh:
            continue
        jp_lines = _decode_text(unity_res.text_assets_jp[stem])
        zh_lines = _decode_text(unity_res.text_assets_zh[stem])

        # Labels
        jp_labels = [l[3:-1] for l in jp_lines if l.startswith("#L(") and l.endswith(")")]
        zh_labels = [l[3:-1] for l in zh_lines if l.startswith("#L(") and l.endswith(")")]
        if len(jp_labels) == len(zh_labels):
            for jl, zl in zip(jp_labels, zh_labels):
                label_map.setdefault(jl, zl)

        # Jump targets
        for cmd in ("#Jump(", "#JumpC(", "#JumpF("):
            j_cmds = [l for l in jp_lines if l.startswith(cmd) and l.endswith(")")]
            z_cmds = [l for l in zh_lines if l.startswith(cmd) and l.endswith(")")]
            if len(j_cmds) == len(z_cmds):
                for jc, zc in zip(j_cmds, z_cmds):
                    j_inner = jc[len(cmd) : -1]
                    z_inner = zc[len(cmd) : -1]
                    if cmd == "#Jump(":
                        label_map.setdefault(j_inner, z_inner)
                    else:
                        jp_p = j_inner.split(",", 1)
                        zh_p = z_inner.split(",", 1)
                        if len(jp_p) == 2 and len(zh_p) == 2:
                            label_map.setdefault(jp_p[1], zh_p[1])

        # Select / SelectLimited choices
        j_sels = [p for l in jp_lines if (p := _parse_select_args(l)) is not None]
        z_sels = [p for l in zh_lines if (p := _parse_select_args(l)) is not None]
        if len(j_sels) == len(z_sels):
            for (jkind, jargs), (zkind, zargs) in zip(j_sels, z_sels):
                if jkind != zkind or len(jargs) != len(zargs):
                    continue
                if jkind == "#Select":
                    for ja, za in zip(jargs[1:], zargs[1:]):
                        choice_map[ja] = za
                        choice_map[_strip_ruby(ja)] = za
                else:  # #SelectLimited(count, text1, flag1, text2, flag2, ...)
                    for idx in range(1, len(jargs), 2):
                        choice_map[jargs[idx]] = zargs[idx]
                        choice_map[_strip_ruby(jargs[idx])] = zargs[idx]

        # Speakers & dialogue blocks (pair blocks when counts match or by #L section)
        jp_blocks = _parse_mes_blocks(jp_lines)
        zh_blocks = _parse_mes_blocks(zh_lines)

        def _record_pair(jb, zb):
            _, _, _, jbody, jspk = jb
            _, _, _, zbody, zspk = zb
            if jspk and zspk:
                speaker_map.setdefault(jspk, zspk)
                speaker_map.setdefault(_strip_ruby(jspk), zspk)
            j_norm = _norm_jp("\n".join(jbody))
            if j_norm:
                dialogue_map.setdefault(j_norm, "\n".join(zbody))

        if len(jp_blocks) == len(zh_blocks):
            for jb, zb in zip(jp_blocks, zh_blocks):
                _record_pair(jb, zb)
        else:
            # Align section-by-section using label_map
            jp_by_sec: dict[str, list] = {}
            zh_by_sec: dict[str, list] = {}
            for jb in jp_blocks:
                jp_by_sec.setdefault(jb[2], []).append(jb)
            for zb in zh_blocks:
                zh_by_sec.setdefault(zb[2], []).append(zb)
            for jl, jlist in jp_by_sec.items():
                zl = label_map.get(jl)
                if zl and zl in zh_by_sec and len(jlist) == len(zh_by_sec[zl]):
                    for jb, zb in zip(jlist, zh_by_sec[zl]):
                        _record_pair(jb, zb)

    return label_map, speaker_map, choice_map, dialogue_map


def _extract_mes_sta_arg(line: str) -> str:
    if line.startswith("#MesSta(") and line.endswith(")"):
        return line[8:-1].strip()
    return ""


def _build_file_pairs(
    jp_lines: list[str],
    zh_lines: list[str],
    label_map: dict[str, str],
) -> tuple[
    dict[str, list[tuple[str, list[str], str, str]]],
    list[tuple[str, list[str], str, str]],
]:
    """Build per-section and file-wide `(norm_jp, zh_body_lines, zh_speaker, pc_voice_arg)` lists."""
    jp_blocks = _parse_mes_blocks(jp_lines)
    zh_blocks = _parse_mes_blocks(zh_lines)

    by_sec: dict[str, list[tuple[str, list[str], str, str]]] = {}
    all_pairs: list[tuple[str, list[str], str, str]] = []

    if len(jp_blocks) == len(zh_blocks):
        for jb, zb in zip(jp_blocks, zh_blocks):
            varg = _extract_mes_sta_arg(zh_lines[zb[0]]) or _extract_mes_sta_arg(jp_lines[jb[0]])
            item = (_norm_jp("\n".join(jb[3])), zb[3], zb[4], varg)
            by_sec.setdefault(jb[2], []).append(item)
            all_pairs.append(item)
        return by_sec, all_pairs

    # Group by section and align matching sections
    jp_sec: dict[str, list] = {}
    zh_sec: dict[str, list] = {}
    for jb in jp_blocks:
        jp_sec.setdefault(jb[2], []).append(jb)
    for zb in zh_blocks:
        zh_sec.setdefault(zb[2], []).append(zb)

    for jl, jlist in jp_sec.items():
        zl = label_map.get(jl)
        zlist = zh_sec.get(zl, []) if zl else []
        for jb, zb in zip(jlist, zlist):
            varg = _extract_mes_sta_arg(zh_lines[zb[0]]) or _extract_mes_sta_arg(jp_lines[jb[0]])
            item = (_norm_jp("\n".join(jb[3])), zb[3], zb[4], varg)
            by_sec.setdefault(jl, []).append(item)
            all_pairs.append(item)

    return by_sec, all_pairs


def _merge_single_story(
    orig_lines: list[str],
    pc_jp_lines: list[str],
    pc_zh_lines: list[str],
    label_map: dict[str, str],
    speaker_map: dict[str, str],
    choice_map: dict[str, str],
    global_dialogue_map: dict[str, str],
    *,
    port_pc_voices: bool = False,
) -> tuple[list[str], int, int, int, int, int]:
    """Merge Chinese text (and optionally PC full voices) onto one Android original script."""
    # Clean known typos in original Android scripts
    cleaned: list[str] = []
    for line in orig_lines:
        if line == "#MesEnd()、":
            cleaned.append("#MesEnd()")
        elif line == "#ImgBackOff()】":
            cleaned.append("#ImgBackOff()")
        else:
            cleaned.append(line)

    # Also build file-local label/choice/speaker maps
    local_labels = dict(label_map)
    jp_l = [l[3:-1] for l in pc_jp_lines if l.startswith("#L(") and l.endswith(")")]
    zh_l = [l[3:-1] for l in pc_zh_lines if l.startswith("#L(") and l.endswith(")")]
    if len(jp_l) == len(zh_l):
        for jl, zl in zip(jp_l, zh_l):
            local_labels[jl] = zl

    by_sec, all_pairs = _build_file_pairs(pc_jp_lines, pc_zh_lines, local_labels)
    file_exact: dict[str, tuple[list[str], str]] = {}
    for norm_jp, zbody, _zspk, varg in all_pairs:
        if norm_jp and norm_jp not in file_exact:
            file_exact[norm_jp] = (zbody, varg)

    # Index blocks by start line
    orig_blocks = _parse_mes_blocks(cleaned)
    block_by_start = {b[0]: b for b in orig_blocks}

    # Track cursor per section for sequential matching of duplicate short lines (e.g., "「……」")
    sec_cursors: dict[str, int] = {}

    def _find_translation(label: str, body: list[str]) -> tuple[list[str] | None, str]:
        norm = _norm_jp("\n".join(body))
        if not norm:
            return body, ""

        # 1. Sequential exact match within same section
        sec_list = by_sec.get(label, [])
        cur = sec_cursors.get(label, 0)
        window_end = min(len(sec_list), cur + 40)
        for idx in range(cur, window_end):
            if sec_list[idx][0] == norm:
                sec_cursors[label] = idx + 1
                return sec_list[idx][1], sec_list[idx][3]

        # 2. Fuzzy match within local section window (handles minor PC/Android phrasing tweaks)
        best_ratio = 0.0
        best_idx = -1
        for idx in range(cur, min(len(sec_list), cur + 20)):
            cand = sec_list[idx][0]
            if not cand:
                continue
            r = difflib.SequenceMatcher(None, norm, cand).ratio()
            if r > best_ratio:
                best_ratio = r
                best_idx = idx
        if best_ratio >= 0.72 and best_idx != -1:
            sec_cursors[label] = best_idx + 1
            return sec_list[best_idx][1], sec_list[best_idx][3]

        # 3. File-wide exact match
        if norm in file_exact:
            return file_exact[norm]

        # 4. Global exact match across all scripts
        if norm in global_dialogue_map:
            return global_dialogue_map[norm].splitlines(), ""

        return None, ""

    out: list[str] = []
    matched = 0
    total = 0
    orig_voiced = 0
    ported_voices = 0
    final_voiced = 0
    i = 0
    n = len(cleaned)
    while i < n:
        line = cleaned[i]
        if i in block_by_start:
            sta_idx, end_idx, lbl, body, _spk = block_by_start[i]
            orig_varg = _extract_mes_sta_arg(line)
            if orig_varg:
                orig_voiced += 1
            total += 1
            zh_body, pc_varg = _find_translation(lbl, body)
            if port_pc_voices and not orig_varg and pc_varg:
                out.append(f"#MesSta({pc_varg})")
                ported_voices += 1
                final_voiced += 1
            else:
                out.append(line)  # #MesSta(...)
                if orig_varg:
                    final_voiced += 1
            if zh_body is not None:
                out.extend(zh_body)
                matched += 1
            else:
                out.extend(body)
            i = end_idx
            continue

        if line.startswith("#L(") and line.endswith(")"):
            key = line[3:-1]
            out.append(f"#L({local_labels.get(key, key)})")
        elif line.startswith("#Jump(") and line.endswith(")"):
            key = line[6:-1]
            out.append(f"#Jump({local_labels.get(key, key)})")
        elif line.startswith("#JumpC(") and line.endswith(")"):
            parts = line[7:-1].split(",", 1)
            if len(parts) == 2:
                out.append(f"#JumpC({parts[0]},{local_labels.get(parts[1], parts[1])})")
            else:
                out.append(line)
        elif line.startswith("#JumpF(") and line.endswith(")"):
            parts = line[7:-1].split(",", 1)
            if len(parts) == 2:
                out.append(f"#JumpF({parts[0]},{local_labels.get(parts[1], parts[1])})")
            else:
                out.append(line)
        elif line.startswith("#MesName(") and line.endswith(")"):
            spk = line[9:-1]
            if not spk:
                out.append(line)
            else:
                zh_spk = speaker_map.get(spk) or speaker_map.get(_strip_ruby(spk)) or spk
                out.append(f"#MesName({zh_spk})")
        elif (sel := _parse_select_args(line)) is not None:
            kind, args = sel
            new_args = list(args)
            if kind == "#Select":
                for idx in range(1, len(new_args)):
                    a = new_args[idx]
                    new_args[idx] = choice_map.get(a) or choice_map.get(_strip_ruby(a)) or a
            else:
                for idx in range(1, len(new_args), 2):
                    a = new_args[idx]
                    new_args[idx] = choice_map.get(a) or choice_map.get(_strip_ruby(a)) or a
            out.append(f"{kind}({','.join(new_args)})")
        else:
            out.append(line)
        i += 1

    return out, total, matched, orig_voiced, ported_voices, final_voiced


def merge_scripts(
    unity_res: ExtractedUnityResources,
    decoded_script_dir: Path,
    *,
    port_pc_voices: bool = False,
) -> ScriptMergeStats:
    """Port all 32 localized script and table files into `decoded/assets/script/`."""
    stats = ScriptMergeStats()

    # 1. Table & metadata scripts (direct UTF-8 copy minus BOM + tiny Android fixes)
    for fn in TABLE_TEXT_FILES:
        stem = Path(fn).stem
        dst = decoded_script_dir / fn
        if stem not in unity_res.text_assets_zh or not dst.exists():
            continue

        orig_bytes = dst.read_bytes()
        zh_bytes = unity_res.text_assets_zh[stem]
        if zh_bytes.startswith(b"\xef\xbb\xbf"):
            zh_bytes = zh_bytes[3:]

        if fn == "C07_01.csv":
            # Preserve Android's original trailing `|0` flag on the last chart node
            orig_lines = orig_bytes.decode("cp932", errors="replace").splitlines()
            zh_lines = zh_bytes.decode("utf-8", errors="replace").splitlines()
            if len(orig_lines) == len(zh_lines):
                fixed = []
                for ol, zl in zip(orig_lines, zh_lines):
                    if ol.endswith("|0") and zl.endswith("|1"):
                        fixed.append(zl[:-2] + "|0")
                    else:
                        fixed.append(zl)
                zh_bytes = ("\r\n".join(fixed) + "\r\n").encode("utf-8")
        elif fn == "credit.txt":
            text = zh_bytes.decode("utf-8", errors="replace")
            text = re.sub(r"(%rDWANGO[^\r\n]*)ー", r"\1", text)
            zh_bytes = text.encode("utf-8")

        dst.write_bytes(zh_bytes)
        stats.table_files_written += 1

    # 2. Build cross-file bilingual lookup maps from PC JP/ZH TextAssets
    label_map, speaker_map, choice_map, global_dialogue_map = _build_global_maps(unity_res)

    # 3. Merge all 14 story scripts onto the Android Shift-JIS command skeletons
    for fn in STORY_SCRIPT_FILES:
        stem = Path(fn).stem
        dst = decoded_script_dir / fn
        if not dst.exists() or stem not in unity_res.text_assets_zh or stem not in unity_res.text_assets_jp:
            continue

        orig_lines = dst.read_bytes().decode("cp932", errors="replace").splitlines()
        pc_jp_lines = _decode_text(unity_res.text_assets_jp[stem])
        pc_zh_lines = _decode_text(unity_res.text_assets_zh[stem])

        merged_lines, total_b, matched_b, orig_v, ported_v, final_v = _merge_single_story(
            orig_lines,
            pc_jp_lines,
            pc_zh_lines,
            label_map,
            speaker_map,
            choice_map,
            global_dialogue_map,
            port_pc_voices=port_pc_voices,
        )
        dst.write_bytes(("\r\n".join(merged_lines) + "\r\n").encode("utf-8"))

        stats.story_files_written += 1
        stats.total_dialogue_blocks += total_b
        stats.matched_dialogue_blocks += matched_b
        stats.unmatched_dialogue_blocks += total_b - matched_b
        stats.original_voiced_blocks += orig_v
        stats.ported_voice_blocks += ported_v
        stats.final_voiced_blocks += final_v

    return stats
