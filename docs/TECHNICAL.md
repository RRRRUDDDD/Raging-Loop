# 技术架构与移植原理解析

本文档记录将 PC（Unity）版【黄泉汉化之宴】简体中文补丁移植到安卓原生引擎版 `kemco.ragingloop` (v1.1.7) 的核心技术细节。

## 1. 跨引擎差异概览

| 维度 | PC 版（Steam / Unity 2018.3） | 安卓版（`kemco.ragingloop` 1.1.7） | 移植方案 |
| --- | --- | --- | --- |
| 脚本存储 | `ragingloop_Data/resources.assets`（71 个 TextAsset，含 JP/ZH 双套） | `assets/script/*.txt` & `*.csv`（Shift-JIS 编码） | 解析 Unity `SerializedFile` v17，以安卓指令为骨架合并文本，输出 UTF-8 |
| 字体与码表 | `resources.assets` 内嵌 `neythal-regular` 自定义码表字库（3,898 字形） | 系统默认字体（通过 `android.graphics.Paint` 绘制纹理） | 提取 `neythal-regular` 为 `assets/RagingLoopChinese.ttf`，在 `Resource.smali` 挂载 |
| 硬编码 UI 文案 | `Managed/Assembly-CSharp.dll` 的 `.NET #US` 用户字符串堆 | `smali/kemco/ragingloop/model/*.smali` 常量字符串 | 运行时解析 `#US` 堆（位于日文 eShop 锚点后），动态注入对应 smali 常量 |
| 贴图资源 | `StreamingAssets/ZH/{ui,background,popup,thumb}/` | `assets/{*.png,background/,popup/,thumb/}` | 同规格直接拷贝，32 张尺寸或格式差异图片使用 Lanczos 重采样与格式转换 |
| 文本排版 | Unity UI 渲染 | `Message.smali` 逐字生成 `Sprite` 并按 `fontSize` 步进 | 扩充中文标点匹配正则，改为按 `Sprite.width` 比例步进 |

---

## 2. Unity `resources.assets` 解析（`scripts/unity_assets.py`）

PC 汉化包的 `resources.assets` 为 Unity `2018.3.10f1` 生成的 `SerializedFile`（version 17，little-endian，无 TypeTree）：

1. 读取文件头 `meta_size`、`file_size`、`version`、`data_offset`、`endian` 及类型表（`class_id` 列表）。
2. 遍历对象表，筛选两类对象：
   - `class_id == 49`（`TextAsset`）：读取 4 字节对齐的名称与脚本文本字节流。同名对象存在日文/中文两个版本，按日文假名（`U+3040..U+30FF`）出现频次自动区分 `jp` 与 `zh`。
   - `class_id == 128`（`Font`）：定位 `neythal-regular` 对象，在其二进制块中查找 4 字节对齐的 `(uint32 length, 0x00010000 sfnt header)` 提取完整的 `RagingLoopChinese.ttf`（1,031,652 字节）。

---

## 3. 安卓骨架保留式剧本合并（`scripts/script_merger.py`）

直接用 PC 剧本覆盖安卓剧本会导致崩溃或演出错乱，原因在于 PC 剧本包含大量安卓引擎未实现的指令（如 `#Trophy`、`#SoundEffect`、`#SpriteStudioOn`、`#SpriteStudioOff` 以及双参数 `#WipeIn(0,10)`）。

因此 `script_merger.py` 采用**双语对齐 + 骨架保留**策略：

1. **数据表类文件**（18 个：`C00_01.csv`–`C07_01.csv`、`Clist00.txt`–`Clist07.txt`、`keylist.txt`、`credit.txt`）：去除 UTF-8 BOM 后直接写入，并保留 `C07_01.csv` 安卓版尾列标记位与修复 `credit.txt` 多余符号。
2. **剧情类文件**（14 个：`scenario01`–`08`、`extra01`–`05`、`gameover`）：
   - 先用所有成对的 `(PC_JP, PC_ZH)` 剧本构建全局 `#L` 标签、角色名（去注音 `%rbs...{...}%rbe`）、选项文本及台词映射表。
   - 保留安卓原版剧本的全部演出与控制指令（并清理原版脚本中 `#MesEnd()、`、`#ImgBackOff()】` 两处排版笔误）。
   - 对每个 `#MesSta() ... #MesEnd()` 块，优先在同 `#L` 章节窗口内按规范化日文顺序精确匹配，其次进行局部模糊匹配（相似度 ≥ 0.72），最后回退至全文件与全局映射表。

---

## 4. `.NET #US` 堆提取（`scripts/dll_extractor.py`）

【黄泉汉化之宴】使用自定义字库码表对剧本及游戏内绘制文字进行了字符重映射。为避免在开源仓库中存储任何汉化组文本，`dll_extractor.py` 在构建时直接解析 `Assembly-CSharp.dll` 的 CLI 元数据（`BSJB` 签名 → `#US` 流），定位日文字符串锚点（`ニンテンドーeショップ`）后紧邻的 87 条连续本地化字符串，映射到以下安卓 smali 类：

- `ChartSelectModel.smali`（8 组章节标签与标题）
- `EndingListModel.smali` 及 `$3..$6`（27 条 Bad Hint + 4 条 End Hint）
- `ExtraModel.smali`（5 篇番外标题与完整简介）
- `SaveLoadModel2.smali`、`TitleModel.smali`、`MenuUI.smali`、`OptionModel.smali`、`MainModel$33.smali`

---

## 5. Smali 引擎层补丁一览（`scripts/smali_patcher.py`）

| 目标类 | 修改说明 |
| --- | --- |
| `Script.smali` / `ChartDetailModel.smali` / `DownloadActivity.smali` | `InputStreamReader` 编码由 `"SJIS"` 改为 `"UTF-8"` |
| `Resource.smali` | 新增 `zhTypeface` 缓存与 `getZhTypeface()`，在两处文字纹理渲染 `Paint` 上设置 `RagingLoopChinese.ttf` |
| `Message.smali` | 扩展中文全角标点禁则正则；字符横坐标推进由固定 `fontSize` 改为 `Sprite.width`（最小 1px） |
| `SaveLoadModel2.smali` | `DateUtils.formatDateTime` 标志位由 `0x11` 调整为 `0x20095` |
| `ConsentActivity.smali` / `$JavaScriptInterface` / `$CopyTask` | （可选）将联机 EULA 替换为离线 `file:///android_asset/support_author.html`，提供 `OpenUrl`、`CopyUrl`、`EnterGame` JS 桥接 |
| `DownloadActivity*` / `NovelGameActivity*` / `SaveData` / `ViewController*` / `Koukoku` / `MainModel` / `OptionModel*` / `SaveLoadModel2$2,$3` | 安卓系统弹窗、进度条与 Toast 提示中文化 |
| `res/values/strings.xml` & `res/values-zh-rCN/strings.xml` | 将 `app_name` 与 `title_activity_dmlc` 修改为 `人狼村之谜` |

---

## 6. 全离线内置数据包方案（`scripts/datapack_embedder.py`）

原版安卓客户端首次启动会通过 `DownloadActivity` 从服务器下载约 520 MB 媒体数据（`sound.zip`、`voice.zip`、`OP.mp4`、`ED.mp4`、`LOOP.mp4`）到外部存储目录。启用 `--data-pack`（或 `--pull-adb`）后，构建链采用**APK 内直接流式读取（免解压、不占双倍存储）**策略：

1. **音频直读（BGM / SE / 语音）**：
   - 将 `sound/*.ogg`（49 个）与 `voice/*.ogg`（7,581 个）以 `ZIP_STORED`（不压缩）直接追加写入 `unsigned.apk` 的 `assets/sound/` 与 `assets/voice/`（位于 `zipalign` 与 `apksigner` 之前）。
   - 由于安卓外部存储（FUSE/FAT）大小写不敏感而 APK ZIP 条目区分大小写，打包前依据 `assets/script/sounddef.txt` 自动规范化 5 个音效文件名大小写（`se03x.ogg`、`se14x.ogg`、`se15x.ogg`、`se17x.ogg`、`se18.ogg` → 对应大写 `SE*`）。
   - 修改 `SoundResource.smali`：将 BGM 与语音调用由 `createExternalBGM` 切换为引擎原生的 `createAssetBGM`（走 `AssetManager.openFd()`），将 `loadExternalSE` 改为通过 `AssetManager.openFd()` 加载并立即关闭描述符。
2. **视频直读（OP / ED / LOOP）**：
   - 将 `OP.mp4`、`ED.mp4`、`LOOP.mp4` 拷贝至 `res/raw/op.mp4`、`ed.mp4`、`loop.mp4`，并在 `apktool.yml` 的 `doNotCompress` 中加入 `mp4`，确保 `aapt2` 以未压缩形式打包并生成资源 ID。
   - 修改 `ViewController$4.smali`：按小写去后缀名查找 `res/raw` 资源 ID，命中时调用 `VideoView.setVideoURI("android.resource://<pkg>/<resId>")` 直接播放，未命中时回退至原外部路径。
3. **跳过联网校验**：
   - 修改 `DownloadActivity.checkFiles()` 直接返回 `true`，启动即无缝进入 `NovelGameActivity`。

---

## 7. PC 全语音无损移植方案（`scripts/voice_porter.py`）

安卓原生引擎（`MainModel`、`SoundResource`、`BackLogModel`）本身完全支持通过 `#MesSta(语音名, 角色ID)` 播放 `voice/<语音名>.ogg` 并在对话日志中重播，只是安卓原版仅收录了 7,706 句语音（教学、Bad End、暴露模式无配音，主线与番外亦大量留空）。启用 `--pc-game` 后：

1. **纯 Python 无损 FSB5 → Ogg Vorbis 重封装（零转码、零外部库）**：
   - 解析 PC 版 `ragingloop_Data/resources.assets` 中全部 `AudioClip`（`class_id == 83`，共 21,575 条），定位其在 `resources.resource` 中的 FSB5 Vorbis 字节偏移与长度。
   - 直接解析 PC 版 `UnityPlayer.dll`（PE32/PE32+）内嵌的 FMOD 预置 Vorbis 码本头查表（支持独立表项与基址+补丁差分表项），按 `VORBISDATA` 中的 `crc32` 精确还原 Setup Header（覆盖全部 24 类码本，100% CRC32 校验一致）。
   - 从 Setup Header 尾部反向解析 `vorbis_mode_blockflag[]`，无需 `libvorbis` / `libogg` / `ffmpeg` 即可直接将原始 FSB5 Vorbis 音频包重新封装为带标准 Ogg CRC32、精确 `granulepos` 与样本裁剪尾页的标准 `.ogg` 文件（仅增量提取安卓缺失的 13,510 条语音，约 455 MB）。
2. **剧本 `#MesSta` 语音指令对齐合并**：
   - 在 `script_merger.py`（全量构建）或 `voice_porter.py`（`--from-decoded` 复用模式）中，沿用同 `#L` 章节窗口顺序精确/模糊对齐逻辑，保留安卓已有语音并将留空的 `#MesSta()` 补全为 PC 的 `#MesSta(语音名, 角色ID)`，使全作有语音台词由 7,706 句提升至 **21,391 句**（+13,685 句）。
3. **角色音量滑块全覆盖（`OptionModel.smali`）**：
   - PC 剧本新增使用了角色 ID `0`（？？/ヒグマ）及 `20–26`（驻在、日口庄治、女将、仲居等）。补丁将 `ALL_CHARA` 扩展为覆盖全部 `0–26` 及安卓历史 ID，将原错误归入 `VOICE_CH9`（芹泽千枝实）的 ID `20` 移出，并将 `0, 20, 23–26` 归入 `VOICE_CH18`（“其他角色”滑块，保持首位 ID `18` 不变以兼容既有存档），确保总音量预设与单角色滑块均可正常控制所有新增语音。
