"""Pure-Python .NET `#US` (User Strings) heap parser for `Assembly-CSharp.dll`.

Dynamically extracts the PC translation group's UI, flowchart, ending-hint, and
extra-episode strings from the user-supplied `Assembly-CSharp.dll` at build time,
so no copyrighted translation text is stored in this repository.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass
class DllUiStrings:
    menu_confirm: str
    menu_jump_first_line: str
    choice_tag_word: str
    end_hints: list[str]  # 4 items (EndingListModel$3..6)
    option_reset_confirm: str
    save_write_confirm: str
    save_overwrite_confirm: str
    save_load_confirm: str
    title_exit_confirm: str
    chart_labels: list[str]  # 8 items (also index 0 == TitleModel tutorial label)
    chart_titles: list[str]  # 8 items (0..7)
    bad_hints: list[str]  # 27 items (1..27)
    extra_titles: list[str]  # 5 items
    extra_details: list[str]  # 5 items


def parse_dotnet_user_strings(dll_path: Path) -> list[str]:
    """Read all UTF-16-LE user strings from a .NET assembly's `#US` metadata stream."""
    data = dll_path.read_bytes()
    bsjb = data.find(b"BSJB")
    if bsjb == -1:
        raise ValueError(f"Not a valid .NET assembly (missing BSJB metadata header): {dll_path}")

    us_name_pos = data.find(b"#US\x00", bsjb)
    if us_name_pos == -1 or us_name_pos < bsjb + 8:
        raise ValueError(f"Could not locate #US stream in .NET metadata: {dll_path}")

    us_off, us_size = struct.unpack_from("<II", data, us_name_pos - 8)
    us_blob = data[bsjb + us_off : bsjb + us_off + us_size]

    strings: list[str] = []
    pos = 1  # Leading null entry
    while pos < len(us_blob):
        b0 = us_blob[pos]
        if (b0 & 0x80) == 0:
            length = b0
            pos += 1
        elif (b0 & 0xC0) == 0x80:
            length = ((b0 & 0x3F) << 8) | us_blob[pos + 1]
            pos += 2
        else:
            length = (
                ((b0 & 0x1F) << 24)
                | (us_blob[pos + 1] << 16)
                | (us_blob[pos + 2] << 8)
                | us_blob[pos + 3]
            )
            pos += 4

        if length == 0:
            continue
        raw = us_blob[pos : pos + length - 1]
        pos += length
        try:
            strings.append(raw.decode("utf-16-le"))
        except UnicodeDecodeError:
            strings.append("")

    return strings


def extract_dll_ui_strings(dll_path: Path) -> DllUiStrings:
    """Locate the localized UI string block in `Assembly-CSharp.dll` relative to the JP anchor."""
    us = parse_dotnet_user_strings(dll_path)

    # In the PC patch's Assembly-CSharp.dll, the localized UI string table starts
    # immediately after the Japanese Nintendo eShop notice string.
    anchor_idx = None
    for idx, text in enumerate(us):
        if "ニンテンドーeショップ" in text and "レイジングループ" in text:
            anchor_idx = idx
            break

    if anchor_idx is None:
        raise ValueError(
            "Could not find expected Japanese anchor string in Assembly-CSharp.dll. "
            "Please make sure you supplied the PC Chinese patch's Assembly-CSharp.dll."
        )

    base = anchor_idx + 1
    if base + 87 >= len(us):
        raise ValueError("Assembly-CSharp.dll #US table is shorter than expected.")

    menu_confirm = us[base + 0]          # US[908]
    menu_jump_first_line = us[base + 1]  # US[909]
    jump_save_note = us[base + 15]       # US[923] -> contains the 2-char encoded word for "选项"
    end_hints = us[base + 16 : base + 20]  # US[924..927]
    option_reset = us[base + 23].replace("\n", "@n")  # US[931]
    save_write = us[base + 25]           # US[933]
    save_overwrite = us[base + 26]       # US[934]
    save_load = us[base + 28]            # US[936]
    title_exit = us[base + 33]           # US[941]
    chart_labels = us[base + 34 : base + 42]  # US[942..949]
    chart_titles = us[base + 42 : base + 50]  # US[950..957]
    bad_hints = us[base + 50 : base + 77]     # US[958..984]
    extra_titles = us[base + 77 : base + 82]  # US[985..989]
    extra_details = us[base + 82 : base + 87]  # US[990..994]

    # Sanity validation on numeric prefixes/suffixes so offset drift fails loudly
    if not chart_titles[0].startswith("0.") or not bad_hints[0].endswith("1"):
        raise ValueError(
            "Extracted Assembly-CSharp.dll UI strings failed sanity check "
            f"(chart_titles[0]={chart_titles[0]!r}, bad_hints[0]={bad_hints[0]!r})."
        )

    # Derive the 2-char encoded word for "选项" from menu_jump_first_line (e.g., "要跳至下一选项吗？")
    # Characters right before the final 2 chars ("吗？") are the 2-char "选项" token.
    choice_word = menu_jump_first_line[-4:-2] if len(menu_jump_first_line) >= 4 else jump_save_note[5:7]

    return DllUiStrings(
        menu_confirm=menu_confirm,
        menu_jump_first_line=menu_jump_first_line,
        choice_tag_word=choice_word,
        end_hints=end_hints,
        option_reset_confirm=option_reset,
        save_write_confirm=save_write,
        save_overwrite_confirm=save_overwrite,
        save_load_confirm=save_load,
        title_exit_confirm=title_exit,
        chart_labels=chart_labels,
        chart_titles=chart_titles,
        bad_hints=bad_hints,
        extra_titles=extra_titles,
        extra_details=extra_details,
    )
