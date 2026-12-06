"""Smali & Android resource patcher for `kemco.ragingloop` (v1.1.7).

Applies:
1. Script & chart reader encoding switch: `SJIS` -> `UTF-8`
2. Custom remapped Chinese font loader (`assets/RagingLoopChinese.ttf`) in `Resource.smali`
3. Chinese punctuation & proportional glyph width advance in `Message.smali`
4. Save-slot timestamp format flags in `SaveLoadModel2.smali`
5. Offline local welcome/credits WebView (`assets/support_author.html`) in `ConsentActivity`
6. In-game UI strings extracted dynamically from the user's `Assembly-CSharp.dll`
7. Android native dialog / toast / app-name Simplified Chinese localization
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from .dll_extractor import DllUiStrings


def smali_escape(text: str) -> str:
    """Encode a Unicode string as an Android smali `const-string` literal body."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "'":
            out.append("\\'")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 0x20 <= code <= 0x7E:
            out.append(ch)
        else:
            out.append(f"\\u{code:04x}")
    return "".join(out)


def _replace_exact(path: Path, old: str, new: str, *, required: bool = True) -> bool:
    content = path.read_text(encoding="utf-8")
    if new in content and old not in content:
        return False  # Already patched (idempotent)
    if old not in content:
        if required:
            raise RuntimeError(f"Expected anchor not found in {path.name}: {old[:100]!r}")
        return False
    path.write_text(content.replace(old, new, 1), encoding="utf-8")
    return True


def _replace_const_strings(path: Path, pairs: list[tuple[str, str]]) -> int:
    """Replace exact smali `const-string` literal bodies `(jp_plain, zh_plain)` in a smali file."""
    content = path.read_text(encoding="utf-8")
    changed = 0
    for old_plain, new_plain in pairs:
        old_lit = f'"{smali_escape(old_plain)}"'
        new_lit = f'"{smali_escape(new_plain)}"'
        if old_lit in content:
            content = content.replace(old_lit, new_lit)
            changed += 1
    if changed:
        path.write_text(content, encoding="utf-8")
    return changed


# ---------------------------------------------------------------------------
# 1. Encoding: SJIS -> UTF-8
# ---------------------------------------------------------------------------
def _patch_utf8_readers(smali_root: Path) -> None:
    targets = [
        smali_root / "kemco/ragingloop/model/Script.smali",
        smali_root / "kemco/ragingloop/model/ChartDetailModel.smali",
        smali_root / "kemco/ragingloop/DownloadActivity.smali",
    ]
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if '"SJIS"' in text:
            path.write_text(text.replace('"SJIS"', '"UTF-8"'), encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Custom Chinese Typeface Loader in Resource.smali
# ---------------------------------------------------------------------------
_RESOURCE_GET_ZH_TYPEFACE = """
.method public static getZhTypeface()Landroid/graphics/Typeface;
    .locals 2

    sget-object v0, Lkemco/ragingloop/Resource;->zhTypeface:Landroid/graphics/Typeface;

    if-nez v0, :cond_0

    sget-object v1, Lkemco/ragingloop/Resource;->context:Landroid/content/Context;

    if-eqz v1, :cond_0

    :try_start_0
    invoke-virtual {v1}, Landroid/content/Context;->getAssets()Landroid/content/res/AssetManager;

    move-result-object v1

    const-string v0, "RagingLoopChinese.ttf"

    invoke-static {v1, v0}, Landroid/graphics/Typeface;->createFromAsset(Landroid/content/res/AssetManager;Ljava/lang/String;)Landroid/graphics/Typeface;

    move-result-object v0

    sput-object v0, Lkemco/ragingloop/Resource;->zhTypeface:Landroid/graphics/Typeface;
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    goto :cond_0

    :catch_0
    move-exception v1

    invoke-static {v1}, Lkemco/ragingloop/NLog;->printStackTrace(Ljava/lang/Exception;)V

    const/4 v0, 0x0

    :cond_0
    return-object v0
.end method
"""


def _patch_resource_font(smali_root: Path) -> None:
    path = smali_root / "kemco/ragingloop/Resource.smali"
    text = path.read_text(encoding="utf-8")
    if "getZhTypeface()Landroid/graphics/Typeface;" in text:
        return

    # Add static Typeface cache field
    text = text.replace(
        ".field private static final p:Landroid/graphics/Paint;\n",
        ".field private static final p:Landroid/graphics/Paint;\n\n.field private static zhTypeface:Landroid/graphics/Typeface;\n",
        1,
    )

    # Insert getZhTypeface() helper right before addDestroyTexture
    text = text.replace(
        ".method public static addDestroyTexture(Lkemco/ragingloop/Texture;)V",
        _RESOURCE_GET_ZH_TYPEFACE.lstrip("\n") + "\n.method public static addDestroyTexture(Lkemco/ragingloop/Texture;)V",
        1,
    )

    # Hook Paint.setTypeface in both bitmap text renderers
    text = text.replace(
        "    invoke-virtual {v11, v6}, Landroid/graphics/Paint;->setAntiAlias(Z)V\n",
        (
            "    invoke-virtual {v11, v6}, Landroid/graphics/Paint;->setAntiAlias(Z)V\n\n"
            "    invoke-static {}, Lkemco/ragingloop/Resource;->getZhTypeface()Landroid/graphics/Typeface;\n\n"
            "    move-result-object v7\n\n"
            "    if-eqz v7, :cond_zh_tf2\n\n"
            "    invoke-virtual {v11, v7}, Landroid/graphics/Paint;->setTypeface(Landroid/graphics/Typeface;)Landroid/graphics/Typeface;\n\n"
            "    :cond_zh_tf2\n"
        ),
        1,
    )
    text = text.replace(
        "    invoke-virtual {v10, v3}, Landroid/graphics/Paint;->setAntiAlias(Z)V\n",
        (
            "    invoke-virtual {v10, v3}, Landroid/graphics/Paint;->setAntiAlias(Z)V\n\n"
            "    invoke-static {}, Lkemco/ragingloop/Resource;->getZhTypeface()Landroid/graphics/Typeface;\n\n"
            "    move-result-object v3\n\n"
            "    if-eqz v3, :cond_zh_tf1\n\n"
            "    invoke-virtual {v10, v3}, Landroid/graphics/Paint;->setTypeface(Landroid/graphics/Typeface;)Landroid/graphics/Typeface;\n\n"
            "    :cond_zh_tf1\n"
        ),
        1,
    )
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. Chinese punctuation & proportional glyph width advance in Message.smali
# ---------------------------------------------------------------------------
def _patch_message_layout(smali_root: Path) -> None:
    path = smali_root / "kemco/ragingloop/object/Message.smali"
    old_punct = r'"\u3002|\u3001|\uff1f|\uff01|\\s|\u2026|\uff08|\uff09|\u300c|\u300d|\u300e|\u300f"'
    new_punct = (
        r'"\u3002|\u3001|\uff1f|\uff01|\\s|\u2026|\uff08|\uff09|\u300c|\u300d|\u300e|\u300f'
        r'|\uff0c|\u201c|\u201d|\u2018|\u2019|\u2014|\u300a|\u300b|\u2009"'
    )
    _replace_exact(path, old_punct, new_punct, required=False)

    text = path.read_text(encoding="utf-8")
    if ":cond_zh_adv" not in text:
        old_adv = (
            "    iget-wide v8, v1, Lkemco/ragingloop/object/Message;->mesX:D\n\n"
            "    iget v4, v1, Lkemco/ragingloop/object/Message;->fontSize:I\n\n"
            "    int-to-double v12, v4\n\n"
            "    add-double/2addr v8, v12\n"
        )
        new_adv = (
            "    iget-wide v8, v1, Lkemco/ragingloop/object/Message;->mesX:D\n\n"
            "    iget v4, v3, Lkemco/ragingloop/Sprite;->width:I\n\n"
            "    if-gtz v4, :cond_zh_adv\n\n"
            "    const/4 v4, 0x1\n\n"
            "    :cond_zh_adv\n"
            "    int-to-double v12, v4\n\n"
            "    add-double/2addr v8, v12\n"
        )
        _replace_exact(path, old_adv, new_adv, required=True)


# ---------------------------------------------------------------------------
# 4. Offline Local Support / Credits WebView in ConsentActivity
# ---------------------------------------------------------------------------
_CONSENT_COPY_TASK_SMALI = """.class Lgame/kemco/eula2/ConsentActivity$CopyTask;
.super Ljava/lang/Object;
.source "ConsentActivity.java"

# interfaces
.implements Ljava/lang/Runnable;


# instance fields
.field final synthetic this$0:Lgame/kemco/eula2/ConsentActivity;

.field final synthetic val$text:Ljava/lang/String;


# direct methods
.method constructor <init>(Lgame/kemco/eula2/ConsentActivity;Ljava/lang/String;)V
    .locals 0

    iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity$CopyTask;->this$0:Lgame/kemco/eula2/ConsentActivity;

    iput-object p2, p0, Lgame/kemco/eula2/ConsentActivity$CopyTask;->val$text:Ljava/lang/String;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public run()V
    .locals 3

    :try_start_0
    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity$CopyTask;->this$0:Lgame/kemco/eula2/ConsentActivity;

    const-string v1, "clipboard"

    invoke-virtual {v0, v1}, Lgame/kemco/eula2/ConsentActivity;->getSystemService(Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Landroid/content/ClipboardManager;

    if-eqz v0, :cond_0

    const-string v1, "AuthorUrl"

    iget-object v2, p0, Lgame/kemco/eula2/ConsentActivity$CopyTask;->val$text:Ljava/lang/String;

    invoke-static {v1, v2}, Landroid/content/ClipData;->newPlainText(Ljava/lang/CharSequence;Ljava/lang/CharSequence;)Landroid/content/ClipData;

    move-result-object v1

    invoke-virtual {v0, v1}, Landroid/content/ClipboardManager;->setPrimaryClip(Landroid/content/ClipData;)V

    :cond_0
    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity$CopyTask;->this$0:Lgame/kemco/eula2/ConsentActivity;

    const-string v1, "\\u5df2\\u590d\\u5236\\u4f5c\\u8005 GitHub \\u94fe\\u63a5"

    const/4 v2, 0x0

    invoke-static {v0, v1, v2}, Landroid/widget/Toast;->makeText(Landroid/content/Context;Ljava/lang/CharSequence;I)Landroid/widget/Toast;

    move-result-object v0

    invoke-virtual {v0}, Landroid/widget/Toast;->show()V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :catch_0
    return-void
.end method
"""

_CONSENT_EXTRA_METHODS = """
.method public openLocalSupportPage()V
    .locals 4

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->progressbarLayout:Landroid/widget/LinearLayout;

    if-eqz v0, :cond_0

    const/16 v1, 0x8

    invoke-virtual {v0, v1}, Landroid/widget/LinearLayout;->setVisibility(I)V

    :cond_0
    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    const v1, -0xf7f5f0

    invoke-virtual {v0, v1}, Landroid/webkit/WebView;->setBackgroundColor(I)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    invoke-virtual {v0}, Landroid/webkit/WebView;->getSettings()Landroid/webkit/WebSettings;

    move-result-object v0

    const/4 v1, 0x1

    invoke-virtual {v0, v1}, Landroid/webkit/WebSettings;->setJavaScriptEnabled(Z)V

    invoke-virtual {v0, v1}, Landroid/webkit/WebSettings;->setDomStorageEnabled(Z)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    new-instance v2, Landroid/webkit/WebChromeClient;

    invoke-direct {v2}, Landroid/webkit/WebChromeClient;-><init>()V

    invoke-virtual {v0, v2}, Landroid/webkit/WebView;->setWebChromeClient(Landroid/webkit/WebChromeClient;)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    new-instance v2, Lgame/kemco/eula2/ConsentActivity$JavaScriptInterface;

    const/4 v3, 0x0

    invoke-direct {v2, p0, v3}, Lgame/kemco/eula2/ConsentActivity$JavaScriptInterface;-><init>(Lgame/kemco/eula2/ConsentActivity;Lgame/kemco/eula2/ConsentActivity$1;)V

    const-string v3, "kemcoEulaAndroid"

    invoke-virtual {v0, v2, v3}, Landroid/webkit/WebView;->addJavascriptInterface(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    const/4 v1, 0x0

    invoke-virtual {v0, v1}, Landroid/webkit/WebView;->setVerticalScrollBarEnabled(Z)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    invoke-virtual {v0, v1}, Landroid/webkit/WebView;->setHorizontalScrollBarEnabled(Z)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    const-string v2, "file:///android_asset/support_author.html"

    invoke-virtual {v0, v2}, Landroid/webkit/WebView;->loadUrl(Ljava/lang/String;)V

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->webview:Landroid/webkit/WebView;

    invoke-virtual {v0, v1}, Landroid/webkit/WebView;->setVisibility(I)V

    return-void
.end method

.method public openExternalUrl(Ljava/lang/String;)V
    .locals 3

    :try_start_0
    new-instance v0, Landroid/content/Intent;

    const-string v1, "android.intent.action.VIEW"

    invoke-static {p1}, Landroid/net/Uri;->parse(Ljava/lang/String;)Landroid/net/Uri;

    move-result-object v2

    invoke-direct {v0, v1, v2}, Landroid/content/Intent;-><init>(Ljava/lang/String;Landroid/net/Uri;)V

    const/high16 v1, 0x10000000

    invoke-virtual {v0, v1}, Landroid/content/Intent;->addFlags(I)Landroid/content/Intent;

    iget-object v1, p0, Lgame/kemco/eula2/ConsentActivity;->activity:Landroid/app/Activity;

    invoke-virtual {v1, v0}, Landroid/app/Activity;->startActivity(Landroid/content/Intent;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    goto :goto_0

    :catch_0
    invoke-virtual {p0, p1}, Lgame/kemco/eula2/ConsentActivity;->copyToClipboard(Ljava/lang/String;)V

    :goto_0
    return-void
.end method

.method public copyToClipboard(Ljava/lang/String;)V
    .locals 1

    new-instance v0, Lgame/kemco/eula2/ConsentActivity$CopyTask;

    invoke-direct {v0, p0, p1}, Lgame/kemco/eula2/ConsentActivity$CopyTask;-><init>(Lgame/kemco/eula2/ConsentActivity;Ljava/lang/String;)V

    invoke-virtual {p0, v0}, Lgame/kemco/eula2/ConsentActivity;->runOnUiThread(Ljava/lang/Runnable;)V

    return-void
.end method
"""

_CONSENT_JS_BRIDGE_EXTRA = """
.method public OpenUrl(Ljava/lang/String;)V
    .locals 1
    .annotation runtime Landroid/webkit/JavascriptInterface;
    .end annotation

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity$JavaScriptInterface;->this$0:Lgame/kemco/eula2/ConsentActivity;

    invoke-virtual {v0, p1}, Lgame/kemco/eula2/ConsentActivity;->openExternalUrl(Ljava/lang/String;)V

    return-void
.end method

.method public CopyUrl(Ljava/lang/String;)V
    .locals 1
    .annotation runtime Landroid/webkit/JavascriptInterface;
    .end annotation

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity$JavaScriptInterface;->this$0:Lgame/kemco/eula2/ConsentActivity;

    invoke-virtual {v0, p1}, Lgame/kemco/eula2/ConsentActivity;->copyToClipboard(Ljava/lang/String;)V

    return-void
.end method

.method public EnterGame()V
    .locals 1
    .annotation runtime Landroid/webkit/JavascriptInterface;
    .end annotation

    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity$JavaScriptInterface;->this$0:Lgame/kemco/eula2/ConsentActivity;

    invoke-virtual {v0}, Lgame/kemco/eula2/ConsentActivity;->complet()V

    return-void
.end method
"""


def _patch_consent_activity(smali_root: Path, decoded_assets_dir: Path, support_html_src: Path) -> None:
    consent_path = smali_root / "game/kemco/eula2/ConsentActivity.smali"
    js_path = smali_root / "game/kemco/eula2/ConsentActivity$JavaScriptInterface.smali"
    copy_task_path = smali_root / "game/kemco/eula2/ConsentActivity$CopyTask.smali"

    if not consent_path.exists():
        return

    shutil.copy2(support_html_src, decoded_assets_dir / "support_author.html")
    copy_task_path.write_text(_CONSENT_COPY_TASK_SMALI, encoding="utf-8")

    text = consent_path.read_text(encoding="utf-8")
    if "openLocalSupportPage()V" not in text:
        pattern = re.compile(
            r"    iput-boolean v1, p0, Lgame/kemco/eula2/ConsentActivity;->initFlag:Z\s+"
            r"(?:\.line \d+\s+)?"
            r'const-string p1, ""\s+'
            r"iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->consentHtmlStr:Ljava/lang/String;\s+"
            r"(?:\.line \d+\s+)?"
            r"iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->privacypolicyHtmlStr:Ljava/lang/String;\s+"
            r"(?:\.line \d+\s+)?"
            r"new-instance p1, Lgame/kemco/eula2/ConsentActivity\$1;\s+"
            r"iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->activity:Landroid/app/Activity;\s+"
            r"invoke-static \{v0\}, Lgame/kemco/eula2/consentSaveData;->GetConsentVersion\(Landroid/app/Activity;\)Ljava/lang/String;\s+"
            r"move-result-object v1\s+"
            r"invoke-direct \{p1, p0, v0, v1\}, Lgame/kemco/eula2/ConsentActivity\$1;-><init>\(Lgame/kemco/eula2/ConsentActivity;Landroid/app/Activity;Ljava/lang/String;\)V\s+"
            r"iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->kemcoconsetnGet:Lgame/kemco/eula2/kemcoConsetnGet;",
            re.MULTILINE,
        )
        replacement = (
            "    const/4 p1, 0x1\n\n"
            "    iput-boolean p1, p0, Lgame/kemco/eula2/ConsentActivity;->initFlag:Z\n\n"
            '    const-string p1, ""\n\n'
            "    iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->consentHtmlStr:Ljava/lang/String;\n\n"
            "    iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->privacypolicyHtmlStr:Ljava/lang/String;\n\n"
            '    const-string p1, "zh_support"\n\n'
            "    iput-object p1, p0, Lgame/kemco/eula2/ConsentActivity;->language:Ljava/lang/String;\n\n"
            "    iget-boolean v0, p0, Lgame/kemco/eula2/ConsentActivity;->resetFlag:Z\n\n"
            "    if-nez v0, :cond_show_support\n\n"
            "    iget-object v0, p0, Lgame/kemco/eula2/ConsentActivity;->savedata:Lgame/kemco/eula2/consentSaveData;\n\n"
            "    invoke-virtual {v0, p1}, Lgame/kemco/eula2/consentSaveData;->GetConsent(Ljava/lang/String;)Ljava/lang/Boolean;\n\n"
            "    move-result-object p1\n\n"
            "    invoke-virtual {p1}, Ljava/lang/Boolean;->booleanValue()Z\n\n"
            "    move-result p1\n\n"
            "    if-eqz p1, :cond_show_support\n\n"
            "    invoke-virtual {p0}, Lgame/kemco/eula2/ConsentActivity;->complet()V\n\n"
            "    return-void\n\n"
            "    :cond_show_support\n"
            "    invoke-virtual {p0}, Lgame/kemco/eula2/ConsentActivity;->openLocalSupportPage()V"
        )
        new_text, count = pattern.subn(replacement, text, count=1)
        if count != 1:
            raise RuntimeError("Could not locate ConsentActivity.onCreate EULA hook block.")
        new_text = new_text.replace(
            ".method public openWebView(Ljava/lang/String;)V",
            _CONSENT_EXTRA_METHODS.lstrip("\n") + "\n.method public openWebView(Ljava/lang/String;)V",
            1,
        )
        consent_path.write_text(new_text, encoding="utf-8")

    js_text = js_path.read_text(encoding="utf-8")
    if "OpenUrl(Ljava/lang/String;)V" not in js_text:
        js_path.write_text(js_text.rstrip() + "\n" + _CONSENT_JS_BRIDGE_EXTRA, encoding="utf-8")


# ---------------------------------------------------------------------------
# 5. Localized UI Strings (DLL-extracted + Android Native Dialogs)
# ---------------------------------------------------------------------------
def _patch_ui_strings(smali_root: Path, dll_ui: DllUiStrings) -> None:
    # A. In-game canvas strings extracted dynamically from user's Assembly-CSharp.dll
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/ChartSelectModel.smali",
        list(
            zip(
                [
                    "チュートリアル",
                    "ふりだし",
                    "思い出すのをやめた",
                    "明暗",
                    "惨劇前夜に戻った",
                    "黄昏の……",
                    "欠けるな",
                    "魔窟脱出",
                ],
                dll_ui.chart_labels,
            )
        )
        + list(
            zip(
                [
                    "０．導入",
                    "１．起点",
                    "２．濃霧",
                    "３．黄泉",
                    "４．潜入",
                    "５．機知",
                    "６．暗黒",
                    "７．神話",
                ],
                dll_ui.chart_titles,
            )
        ),
    )

    # EndingListModel (27 bad hints) + EndingListModel$3..6 (4 end hints)
    fullwidth_digits = str.maketrans("0123456789", "０１２３４５６７８９")
    bad_pairs = [
        (f"バッドヒント{str(i).translate(fullwidth_digits)}", dll_ui.bad_hints[i - 1])
        for i in range(1, 28)
    ]
    _replace_const_strings(smali_root / "kemco/ragingloop/model/EndingListModel.smali", bad_pairs)
    for idx, cls_num in enumerate((3, 4, 5, 6), start=1):
        _replace_const_strings(
            smali_root / f"kemco/ragingloop/model/EndingListModel${cls_num}.smali",
            [(f"エンドヒント{str(idx).translate(fullwidth_digits)}", dll_ui.end_hints[idx - 1])],
        )

    # ExtraModel (5 extra titles & synopses)
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/ExtraModel.smali",
        [
            ("女ハンターＶＳヒグマ", dll_ui.extra_titles[0]),
            ("ボンクラＶＳラスボス", dll_ui.extra_titles[1]),
            ("ライターＶＳ謎の駅", dll_ui.extra_titles[2]),
            ("少年少女ＶＳ地獄の宿", dll_ui.extra_titles[3]),
            ("羊ＶＳ報告書の山", dll_ui.extra_titles[4]),
            (
                "　　　女ハンターＶＳヒグマ　　　@n@n（種別：ファンタジー／コメディ）@n@n※本編終了後の閲覧を強く推奨※@n@n大いなる北の大地が示した試練は、@n新たなる「神との戦い」だった！@n猛獣相手にボケとツッコミが冴え@nわたる、勇者と詐欺師の奇妙な旅！",
                dll_ui.extra_details[0],
            ),
            (
                "　　　ボンクラＶＳラスボス　　　@n@n（種別：コメディ／ホラー）@n@n※本編終了後の閲覧を強く推奨※@n@n神経質な医者は、悩んでいた。@n終わりはむしろ彼にとっては全ての@n始まりだった。全てのイメージを@nぶち壊して暴走するヤツを止めろ！",
                dll_ui.extra_details[1],
            ),
            (
                "　　　ライターＶＳ謎の駅　　　　@n@n（種別：ホラー）@n@n※本編終了後の閲覧を強く推奨※@n@n不可思議に憧れ続ける者は、やがて@n望まぬ不可思議の訪問を受ける──@n狂気の月光差す冒涜の領域に迷いし@n彼女を、聡明な少年は救えるか。",
                dll_ui.extra_details[2],
            ),
            (
                "　　　少年少女ＶＳ地獄の宿　　　@n@n（種別：コメディ／ラブ）@n@n※本編終了後の閲覧を強く推奨※@n@nやむを得ず村の外に宿を求めた@n「神様」と「祭司」。しかしそこは@nあの詐欺師でさえ音を上げた理不尽@n極まるイヤガラセ旅館だった！！",
                dll_ui.extra_details[3],
            ),
            (
                "　　　　羊ＶＳ報告書の山　　　　@n@n（種別：ドキュメンタリー）@n@n※本編終了後の閲覧を強く推奨※@n@n全部夢だったとしても、夢の中身を@n知りたがる者はいる。例えば、@nあなたとか。聞きたいんでしょう？@n魔性的説明とか、あの子の事とか。",
                dll_ui.extra_details[4],
            ),
        ],
    )

    # SaveLoadModel2 prompts + date format flags
    saveload_path = smali_root / "kemco/ragingloop/model/SaveLoadModel2.smali"
    _replace_const_strings(
        saveload_path,
        [
            ("読み込みますか？", dll_ui.save_load_confirm),
            ("書き込みますか？", dll_ui.save_write_confirm),
            ("上書きしますか？", dll_ui.save_overwrite_confirm),
        ],
    )
    _replace_exact(saveload_path, "    const/16 v4, 0x11\n", "    const v4, 0x20095\n", required=False)

    # TitleModel
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/TitleModel.smali",
        [
            ("チュートリアル", dll_ui.chart_labels[0]),
            ("終了しますか？", dll_ui.title_exit_confirm),
        ],
    )

    # MenuUI & MainModel$33 & OptionModel (in-game canvas prompts)
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/MenuUI.smali",
        [
            ("本当によろしいですか？", dll_ui.menu_confirm),
            (
                "次の選択肢にジャンプしますか？@n（既読扱いになるため@n初回プレイでは非推奨です）",
                dll_ui.menu_jump_first_line + "@n（掀飲鞦忶膞，@n鲸逛巻结绿匎欷摷盲弧）",
            ),
        ],
    )
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/MainModel$33.smali",
        [("(選択肢)", f"({dll_ui.choice_tag_word})")],
    )
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/OptionModel.smali",
        [
            ("yy'年'MM'月'dd'日'kk'時'mm'分'", "yy'年'MM'月'dd'日'kk'时'mm'分'"),
            ("セーブデータと設定を@n初期化しますが@nよろしいですか？", dll_ui.option_reset_confirm),
        ],
    )
    # Android touch-gesture labels (mobile-only UI, rendered via custom font)
    _replace_const_strings(
        smali_root / "kemco/ragingloop/model/OptionConfigModel.smali",
        [
            ("ボタン", "巢诛"),
            ("メニューの中へ", "瞅圢旈譮"),
            ("1本指タッチ", "譮蕭肺鮄"),
            ("1本指[↑]フリック", "譮蕭[↑]诅悆"),
            ("1本指[↓]フリック", "譮蕭[↓]诅悆"),
            ("1本指[←]フリック", "譮蕭[←]诅悆"),
            ("1本指[→]フリック", "譮蕭[→]诅悆"),
        ],
    )

    # B. Android Native Dialog / Toast / ProgressDialog Strings (standard UTF-8 Chinese)
    native_patches: dict[str, list[tuple[str, str]]] = {
        "kemco/ragingloop/DownloadActivity.smali": [
            ("ダウンロード", "下载数据"),
            (
                "ゲーム起動に必要なデータを\nダウンロードします。\n\n取得データ量：約500MB\n推奨空き容量：約1.5GB\n\n十分な空き容量をご確保下さい。\nWi-Fiや定額データサービスの \nご利用を推奨します。 ",
                "即将下载游戏启动所需的数据。\n\n下载数据量：约500MB\n建议剩余空间：约1.5GB\n\n请确保设备拥有充足的存储空间。\n建议在Wi-Fi环境下进行下载。",
            ),
            ("終了する", "退出"),
            ("開始する", "开始下载"),
            ("ファイルをチェックしています。", "正在校验游戏数据..."),
        ],
        "kemco/ragingloop/DownloadActivity$DownloadTask.smali": [
            ("ダウンロードするためのファイルが見つかりません。しばらく時間をおいてお試しください。", "未找到可下载的文件，请稍后再试。"),
            ("通信がタイムアウトしました。アプリを再起動してください。", "网络连接超时，请重启应用后重试。"),
            ("通信中不明なエラーが発生しました。再起動してください。", "通信过程中发生未知错误，请重启应用。"),
            ("ファイルが書き込めませんでした\n十分な空き容量があるか、また通信できる環境か確認してください。", "无法写入文件。\n请检查存储空间是否充足以及网络连接是否正常。"),
            ("通信エラーです。しばらく時間をおいてお試しください。", "网络通信错误，请稍后再试。"),
            ("ファイルのダウンロードに失敗しました", "文件下载失败"),
            ("ファイル", "文件"),
            ("が壊れています。\nアプリを再起動すると再ダウンロードされます。", "已损坏。\n重启应用后将会重新下载。"),
            ("ファイルをダウンロードしています。(", "正在下载游戏文件……("),
            ("キャンセル", "取消"),
        ],
        "kemco/ragingloop/DownloadActivity$ShowDialog.smali": [
            ("エラーが発生しました", "发生错误"),
        ],
        "kemco/ragingloop/DownloadActivity$UnzipTask.smali": [
            ("ファイルの解凍時にエラーが発生しました", "解压文件时发生错误"),
            ("ファイルを解凍しています。", "正在解压游戏数据..."),
        ],
        "kemco/ragingloop/Koukoku.smali": [
            ("アイテムのアンロックに成功しました", "解锁成功"),
        ],
        "kemco/ragingloop/model/MainModel.smali": [
            ("次の選択肢へ", "正在跳至下一选项..."),
            ("タイトル画面の購入ボタンから\n本編の続きを購入することができます", "可通过标题画面的购买按钮\n购买正篇后续内容"),
        ],
        "kemco/ragingloop/model/OptionModel$10.smali": [
            ("初期化しました", "数据初始化完成"),
        ],
        "kemco/ragingloop/model/SaveLoadModel2$2.smali": [
            ("セーブしました", "存档成功"),
        ],
        "kemco/ragingloop/model/SaveLoadModel2$3.smali": [
            ("ロードしました", "读取成功"),
        ],
        "kemco/ragingloop/object/SaveData.smali": [
            ("ロード中です、電源を切らないでください", "正在读取存档，请勿关闭电源"),
            ("セーブ中です、電源を切らないでください", "正在保存存档，请勿关闭电源"),
        ],
        "kemco/ragingloop/NovelGameActivity.smali": [
            (
                "お使いの端末はメモリ容量が少ないため、 低画質モードでの起動をおすすめします。（高画質を選ぶと、動作が固まるなど挙動が不安定になる場合があります） ",
                "检测到设备可用内存较低，建议以低画质模式启动。（选择高画质可能会导致卡顿或运行不稳定）",
            ),
            ("低画質(推奨)", "低画质(推荐)"),
            ("高画質", "高画质"),
            ("確認", "确认"),
            ("進む", "继续"),
            ("閉じる", "关闭"),
            ("アンケートにご協力を！", "问卷调查邀请！"),
            (
                "読了おめでとうございます！アンケートでは本作の感想などを詳しくうかがっております。よりよい制作のため、ぜひお力をお貸し下さい！「ＯＫ」を選ぶとアンケートページにジャンプします（ブラウザが開きます)\n※この先はauスマートパス外のサイトです※",
                "恭喜您通读本作！我们在问卷中详细收集大家对本作的感想，为了创作出更好的作品，恳请您协助填写！选择“确定”将跳转至问卷页面（将打开浏览器）\n※即将前往外部网站※",
            ),
            (
                "読了おめでとうございます！アンケートでは本作の感想などを詳しくうかがっております。よりよい制作のため、ぜひお力をお貸し下さい！「ＯＫ」を選ぶとアンケートページにジャンプします（ブラウザが開きます）  ",
                "恭喜您通读本作！我们在问卷中详细收集大家对本作的感想，为了创作出更好的作品，恳请您协助填写！选择“确定”将跳转至问卷页面（将打开浏览器）",
            ),
            ("ＯＫ", "确定"),
            ("もどる", "返回"),
            ("メモリ不足です！", "内存不足！"),
            (
                "ありがとうございました！ \nレビューはタイトル画面の「レビュー」ボタンから、いつでも書き直しに行けます。",
                "非常感谢！\n您随时可以通过标题画面的“评价”按钮重新修改评价。",
            ),
            ("レビューを書く", "撰写评价"),
            (
                "マーケットでレビューを書いてみませんか？\nお寄せいただいたご意見やご感想は、\nより良い作品を作るのにとても役立ちます！",
                "愿意在应用商店为本作撰写评价吗？\n您宝贵的意见与感想，\n对我们创作出更优秀的作品大有帮助！",
            ),
            ("今は書かない", "暂不评价"),
        ],
        "kemco/ragingloop/NovelGameActivity$14.smali": [
            ("ネットワーク接続中...", "正在连接网络..."),
        ],
        "kemco/ragingloop/ViewController.smali": [
            ("お使いの端末は非対応です(GL_MAX_TEXTURE_SIZE)", "当前设备不兼容(GL_MAX_TEXTURE_SIZE)"),
            ("お使いの端末は非対応です(HEAP_SIZE)", "当前设备不兼容(HEAP_SIZE)"),
        ],
        "kemco/ragingloop/ViewController$4$3.smali": [
            ("♪キリノネガイ", "♪雾之祈愿"),
            ("レイジングループ", "人狼村之谜"),
            ("ん……？", "嗯……？"),
        ],
        "game/kemco/eula2/EulaActivity2.smali": [
            ("閉じる", "关闭"),
        ],
    }

    for rel_path, pairs in native_patches.items():
        target = smali_root / rel_path
        if target.exists():
            _replace_const_strings(target, pairs)


# ---------------------------------------------------------------------------
# 6. Android App Name & Native Dialog Localization (`res/values*/strings.xml`)
# ---------------------------------------------------------------------------
def _patch_android_strings_xml(decoded_dir: Path, app_name: str = "人狼村之谜") -> None:
    localized_strings: dict[str, str] = {
        "app_name": app_name,
        "title_activity_dmlc": app_name,
        "consent_reset_form_message": "确定要重新设置此前的同意事项吗？",
        "dialog_text_pp": "最终用户许可协议（EULA）与\\n隐私政策及声明",
        "dialog_text_reset": "重置同意设置",
        "err_not_access": "通信失败。请检查网络连接后重试。",
        "err_not_access_title": "通信错误",
        "eula2_no": "否",
        "eula2_yes": "是",
        "eula_end_button": "关闭",
        "toast_mes_backkey": "当前无法返回。",
    }
    targets = [
        decoded_dir / "res/values/strings.xml",
        decoded_dir / "res/values-zh-rCN/strings.xml",
    ]
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for key, value in localized_strings.items():
            pat = re.compile(rf'(<string name="{key}">)([^<]*)(</string>)', re.DOTALL)
            if pat.search(text):
                text = pat.sub(lambda m, v=value: f"{m.group(1)}{v}{m.group(3)}", text)
            else:
                text = text.replace(
                    "</resources>",
                    f'    <string name="{key}">{value}</string>\n</resources>',
                )
        path.write_text(text, encoding="utf-8")

    eula_layout = decoded_dir / "res/layout/eula_activity.xml"
    if eula_layout.is_file():
        layout_text = eula_layout.read_text(encoding="utf-8")
        if 'android:text="Close"' in layout_text:
            eula_layout.write_text(
                layout_text.replace('android:text="Close"', 'android:text="@string/eula_end_button"'),
                encoding="utf-8",
            )


# ---------------------------------------------------------------------------
# 7. Offline Embedded Data Pack Patches (Zero-Download / Direct APK Streaming)
# ---------------------------------------------------------------------------
def _patch_embedded_datapack(smali_root: Path) -> None:
    """Route BGM/SE/Voice directly to APK `assets/` and videos to `res/raw/`, skipping downloads."""
    # 7a. DownloadActivity.checkFiles() -> always return true (skip download dialog & CRC check)
    dl_path = smali_root / "kemco/ragingloop/DownloadActivity.smali"
    dl_text = dl_path.read_text(encoding="utf-8")
    check_files_stub = (
        ".method checkFiles()Z\n"
        "    .locals 1\n\n"
        "    const/4 v0, 0x1\n\n"
        "    return v0\n"
        ".end method"
    )
    if check_files_stub not in dl_text:
        patched_dl, count = re.subn(
            r"\.method checkFiles\(\)Z\n.*?\n\.end method",
            check_files_stub,
            dl_text,
            count=1,
            flags=re.DOTALL,
        )
        if count != 1:
            raise RuntimeError("Could not locate `checkFiles()Z` in DownloadActivity.smali")
        dl_path.write_text(patched_dl, encoding="utf-8")

    # 7b. SoundResource: route BGM & Voice to createAssetBGM() and SE to AssetManager.openFd()
    sr_path = smali_root / "kemco/ragingloop/SoundResource.smali"
    sr_text = sr_path.read_text(encoding="utf-8")
    old_bgm_call = "->createExternalBGM(Ljava/lang/String;)Lkemco/ragingloop/SoundResource$SoundObject;"
    new_bgm_call = "->createAssetBGM(Ljava/lang/String;)Lkemco/ragingloop/SoundResource$SoundObject;"
    if old_bgm_call in sr_text:
        sr_text = sr_text.replace(old_bgm_call, new_bgm_call)
        sr_path.write_text(sr_text, encoding="utf-8")

    old_se_load = (
        "    new-instance v1, Ljava/lang/StringBuilder;\n\n"
        "    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V\n\n"
        "    sget-object v3, Lkemco/ragingloop/SoundResource;->filePath:Ljava/lang/String;\n\n"
        "    invoke-virtual {v1, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        "    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
        "    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n"
        "    move-result-object p0\n\n"
        "    invoke-virtual {v0, p0, v2}, Landroid/media/SoundPool;->load(Ljava/lang/String;I)I\n\n"
        "    move-result p0\n"
    )
    new_se_load = (
        "    sget-object v1, Lkemco/ragingloop/SoundResource;->context:Landroid/content/Context;\n\n"
        "    invoke-virtual {v1}, Landroid/content/Context;->getAssets()Landroid/content/res/AssetManager;\n\n"
        "    move-result-object v1\n\n"
        "    invoke-virtual {v1, p0}, Landroid/content/res/AssetManager;->openFd(Ljava/lang/String;)Landroid/content/res/AssetFileDescriptor;\n\n"
        "    move-result-object v1\n\n"
        "    invoke-virtual {v0, v1, v2}, Landroid/media/SoundPool;->load(Landroid/content/res/AssetFileDescriptor;I)I\n\n"
        "    move-result p0\n\n"
        "    invoke-virtual {v1}, Landroid/content/res/AssetFileDescriptor;->close()V\n"
    )
    _replace_exact(sr_path, old_se_load, new_se_load, required=True)

    # 7c. ViewController$4.run(): play OP/ED/LOOP directly from res/raw via android.resource:// URI
    vc4_path = smali_root / "kemco/ragingloop/ViewController$4.smali"
    vc4_text = vc4_path.read_text(encoding="utf-8")
    if ":cond_raw_fallback" not in vc4_text:
        _replace_exact(
            vc4_path,
            ".method public run()V\n    .locals 4\n",
            ".method public run()V\n    .locals 6\n",
            required=True,
        )
        old_video_set = (
            "    iget-object v0, p0, Lkemco/ragingloop/ViewController$4;->this$0:Lkemco/ragingloop/ViewController;\n\n"
            "    invoke-static {v0}, Lkemco/ragingloop/ViewController;->access$500(Lkemco/ragingloop/ViewController;)Landroid/widget/VideoView;\n\n"
            "    move-result-object v0\n\n"
            "    new-instance v1, Ljava/lang/StringBuilder;\n\n"
            "    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V\n\n"
            "    iget-object v2, p0, Lkemco/ragingloop/ViewController$4;->val$filepath:Ljava/lang/String;\n\n"
            "    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    iget-object v2, p0, Lkemco/ragingloop/ViewController$4;->val$name:Ljava/lang/String;\n\n"
            "    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n"
            "    move-result-object v1\n\n"
            "    invoke-virtual {v0, v1}, Landroid/widget/VideoView;->setVideoPath(Ljava/lang/String;)V\n"
        )
        new_video_set = (
            "    iget-object v0, p0, Lkemco/ragingloop/ViewController$4;->this$0:Lkemco/ragingloop/ViewController;\n\n"
            "    invoke-static {v0}, Lkemco/ragingloop/ViewController;->access$500(Lkemco/ragingloop/ViewController;)Landroid/widget/VideoView;\n\n"
            "    move-result-object v0\n\n"
            "    iget-object v1, p0, Lkemco/ragingloop/ViewController$4;->this$0:Lkemco/ragingloop/ViewController;\n\n"
            "    invoke-static {v1}, Lkemco/ragingloop/ViewController;->access$400(Lkemco/ragingloop/ViewController;)Lkemco/ragingloop/NovelGameActivity;\n\n"
            "    move-result-object v1\n\n"
            "    iget-object v2, p0, Lkemco/ragingloop/ViewController$4;->val$name:Ljava/lang/String;\n\n"
            "    sget-object v3, Ljava/util/Locale;->US:Ljava/util/Locale;\n\n"
            "    invoke-virtual {v2, v3}, Ljava/lang/String;->toLowerCase(Ljava/util/Locale;)Ljava/lang/String;\n\n"
            "    move-result-object v2\n\n"
            "    const/16 v3, 0x2e\n\n"
            "    invoke-virtual {v2, v3}, Ljava/lang/String;->lastIndexOf(I)I\n\n"
            "    move-result v3\n\n"
            "    if-lez v3, :cond_raw_nodot\n\n"
            "    const/4 v4, 0x0\n\n"
            "    invoke-virtual {v2, v4, v3}, Ljava/lang/String;->substring(II)Ljava/lang/String;\n\n"
            "    move-result-object v2\n\n"
            "    :cond_raw_nodot\n"
            "    invoke-virtual {v1}, Lkemco/ragingloop/NovelGameActivity;->getPackageName()Ljava/lang/String;\n\n"
            "    move-result-object v3\n\n"
            "    invoke-virtual {v1}, Lkemco/ragingloop/NovelGameActivity;->getResources()Landroid/content/res/Resources;\n\n"
            "    move-result-object v4\n\n"
            "    const-string v5, \"raw\"\n\n"
            "    invoke-virtual {v4, v2, v5, v3}, Landroid/content/res/Resources;->getIdentifier(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)I\n\n"
            "    move-result v4\n\n"
            "    if-eqz v4, :cond_raw_fallback\n\n"
            "    new-instance v2, Ljava/lang/StringBuilder;\n\n"
            "    const-string v5, \"android.resource://\"\n\n"
            "    invoke-direct {v2, v5}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V\n\n"
            "    invoke-virtual {v2, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    const-string v5, \"/\"\n\n"
            "    invoke-virtual {v2, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    invoke-virtual {v2, v4}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;\n\n"
            "    invoke-virtual {v2}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n"
            "    move-result-object v2\n\n"
            "    invoke-static {v2}, Landroid/net/Uri;->parse(Ljava/lang/String;)Landroid/net/Uri;\n\n"
            "    move-result-object v2\n\n"
            "    invoke-virtual {v0, v2}, Landroid/widget/VideoView;->setVideoURI(Landroid/net/Uri;)V\n\n"
            "    goto :cond_raw_done\n\n"
            "    :cond_raw_fallback\n"
            "    new-instance v1, Ljava/lang/StringBuilder;\n\n"
            "    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V\n\n"
            "    iget-object v2, p0, Lkemco/ragingloop/ViewController$4;->val$filepath:Ljava/lang/String;\n\n"
            "    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    iget-object v2, p0, Lkemco/ragingloop/ViewController$4;->val$name:Ljava/lang/String;\n\n"
            "    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n"
            "    move-result-object v1\n\n"
            "    invoke-virtual {v0, v1}, Landroid/widget/VideoView;->setVideoPath(Ljava/lang/String;)V\n\n"
            "    :cond_raw_done\n"
        )
        _replace_exact(vc4_path, old_video_set, new_video_set, required=True)


def _patch_option_voice_sliders(smali_root: Path) -> None:
    """Expand OptionModel voice volume lists to cover all PC character IDs (0 and 20-26).

    - `ALL_CHARA`: adds IDs `0, 23, 24, 25, 26, 86` so the "All Voice" preset controls every
      ported PC character voice.
    - `VOICE_CH9` (芹沢千枝実): removes unused Android ID `20` (which in PC scripts belongs to
      駐在, 95 voiced lines) -> `"4,44"`.
    - `VOICE_CH18` (其他角色 / その他): keeps `18` first (preserving `charaMap` key & save
      compatibility) and adds `0, 20, 23, 24, 25, 26` -> `"18,0,19,20,21,22,23,24,25,26,61"`.
    """
    opt_path = smali_root / "kemco/ragingloop/model/OptionModel.smali"
    text = opt_path.read_text(encoding="utf-8")

    old_all = '"1,4,44,20,5,45,6,46,8,7,47,8,48,12,10,50,9,16,17,11,14,15,13,2,3,18,19,21,22,61"'
    new_all = '"0,1,4,44,5,45,6,46,86,7,47,8,48,12,10,50,9,16,17,11,14,15,13,2,3,18,19,20,21,22,23,24,25,26,61"'
    if old_all in text:
        text = text.replace(old_all, new_all)
    elif new_all not in text:
        raise RuntimeError("Could not locate ALL_CHARA string in OptionModel.smali")

    old_ch9 = (
        "    sget-object v4, Lkemco/ragingloop/model/OptionModel$ButtonName;->VOICE_CH9:Lkemco/ragingloop/model/OptionModel$ButtonName;\n\n"
        '    const-string v5, "4,44,20"\n'
    )
    new_ch9 = (
        "    sget-object v4, Lkemco/ragingloop/model/OptionModel$ButtonName;->VOICE_CH9:Lkemco/ragingloop/model/OptionModel$ButtonName;\n\n"
        '    const-string v5, "4,44"\n'
    )
    if old_ch9 in text:
        text = text.replace(old_ch9, new_ch9, 1)
    elif new_ch9 not in text:
        raise RuntimeError("Could not locate VOICE_CH9 character list in OptionModel.smali")

    old_ch18 = (
        "    sget-object v4, Lkemco/ragingloop/model/OptionModel$ButtonName;->VOICE_CH18:Lkemco/ragingloop/model/OptionModel$ButtonName;\n\n"
        '    const-string v5, "18,19,21,22,61"\n'
    )
    new_ch18 = (
        "    sget-object v4, Lkemco/ragingloop/model/OptionModel$ButtonName;->VOICE_CH18:Lkemco/ragingloop/model/OptionModel$ButtonName;\n\n"
        '    const-string v5, "18,0,19,20,21,22,23,24,25,26,61"\n'
    )
    if old_ch18 in text:
        text = text.replace(old_ch18, new_ch18, 1)
    elif new_ch18 not in text:
        raise RuntimeError("Could not locate VOICE_CH18 character list in OptionModel.smali")

    opt_path.write_text(text, encoding="utf-8")


def apply_all_smali_and_res_patches(
    decoded_dir: Path,
    dll_ui: DllUiStrings,
    *,
    include_support_page: bool = True,
    support_html_src: Path | None = None,
    embed_datapack: bool = False,
    port_pc_voices: bool = False,
) -> None:
    """Apply all bytecode (smali) and Android XML resource patches to `decoded_dir`."""
    smali_root = decoded_dir / "smali"
    if not smali_root.is_dir():
        raise FileNotFoundError(f"Decoded smali directory not found: {smali_root}")

    _patch_utf8_readers(smali_root)
    _patch_resource_font(smali_root)
    _patch_message_layout(smali_root)
    _patch_ui_strings(smali_root, dll_ui)
    _patch_android_strings_xml(decoded_dir)

    if include_support_page:
        if support_html_src is None or not support_html_src.is_file():
            raise FileNotFoundError(f"support_author.html not found: {support_html_src}")
        _patch_consent_activity(smali_root, decoded_dir / "assets", support_html_src)

    if embed_datapack:
        _patch_embedded_datapack(smali_root)

    if port_pc_voices:
        _patch_option_voice_sliders(smali_root)
