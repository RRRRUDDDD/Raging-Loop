# 《人狼村之谜》（レイジングループ / Raging Loop）安卓版简体中文移植

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Target APK](https://img.shields.io/badge/Android%20APK-kemco.ragingloop%20v1.1.7-3DDC84.svg)](#环境准备)
[![GitHub Releases](https://img.shields.io/badge/Releases-Download-2ea44f.svg)](https://github.com/RRRRUDDDD/Raging-Loop/releases/)

本项目提供一套**全自动、纯代码实现**的《人狼村之谜》（*Raging Loop* / *レイジングループ*）安卓版（`kemco.ragingloop` v1.1.7）简体中文补丁移植工具链，能够将 PC 版 **【黄泉汉化之宴】** 简体中文汉化补丁自动提取、对齐、适配并重打包为可安装的安卓简体中文 APK。

> [!TIP]
> 可直接前往 [GitHub Releases](https://github.com/RRRRUDDDD/Raging-Loop/releases/) 下载最新可直接安装的游戏。

> [!IMPORTANT]
> **版权与合规声明**
> - 本代码仓库**不包含任何游戏本体安装包（APK）、解包游戏资源、反编译源码，也不包含任何汉化组文本、字库、图片或二进制文件**。
> - 运行构建脚本前，请自行购买支持正版原作（KEMCO / dwango），并前往【黄泉汉化之宴】官方发布渠道自行获取 PC 简体中文汉化补丁。
> - 本仓库仅开源移植自动化脚本、smali 补丁逻辑及原创启动说明页，仅供技术学习与个人自用。

---

## 核心特性

- **零第三方二进制依赖解析 Unity 资源**：纯 Python 解析 Unity 2018.3（`SerializedFile` v17）格式的 `resources.assets`，自动提取 71 个日/中双语 `TextAsset` 与内嵌的自定义码表字库 `RagingLoopChinese.ttf`。
- **动态提取 .NET 字符串堆**：纯 Python 解析 PC 汉化包 `Assembly-CSharp.dll` 的 `#US` 元数据流，运行时动态提取流程图章节名、27 条 Bad Hint、4 条 End Hint、5 篇暴露模式/番外简介及系统菜单提示，仓库内零硬编码汉化文本。
- **保留安卓指令骨架的剧本对齐合并**：完整保留安卓引擎原生指令（避免注入 PC 独有的 `#Trophy`、`#SoundEffect`、`#SpriteStudioOn/Off` 等不兼容指令），以 `(PC_JP, PC_ZH)` 平行语料逐段对齐并替换台词、标签、跳转目标、角色名与选项，实测 14 篇主线/番外/提示剧本覆盖率 **99.66%**（38,593 / 38,726 台词块）。
- **纹理自动格式转换与尺寸适配**：自动遍历 `StreamingAssets/ZH/`（UI / 背景 / 道具弹窗 / 缩略图），81 张同尺寸图片原样替换，32 张与安卓端尺寸或格式不一致的图片（含 `albumTmb_06.png` → `.jpg`）自动按安卓原始尺寸高质量重采样。
- **安卓引擎层中文排版与渲染适配**：
  - 将 `Script`、`ChartDetailModel`、`DownloadActivity` 的脚本读取编码由 `SJIS` 切换为 `UTF-8`。
  - 在 `Resource.smali` 注入自定义字体加载器，优先加载 `assets/RagingLoopChinese.ttf`。
  - 扩展 `Message.smali` 中文标点禁则匹配，并将字符步进从固定 `fontSize` 改为按实际渲染 `Sprite.width` 比例推进，消除中文排版间距异常。
  - 本地化安卓原生弹窗、Toast、进度条提示及应用名称（`人狼村之谜`），并将联网 EULA 页面替换为离线本地移植说明页（可通过 `--no-support-page` 关闭）。
- **可选全离线内置数据包（零下载、零二次解压）**：支持通过 `--data-pack`（或 `--pull-adb` 直接从已连接设备/模拟器流式提取）将全部音频与 3 段视频（`OP.mp4` / `ED.mp4` / `LOOP.mp4`）以不压缩方式直接内嵌进 APK，启动跳过下载校验、直读 APK 内资源，不额外占用双倍存储空间。
- **可选 PC 全语音无损移植（+13,685 句新增配音）**：支持通过 `--pc-game` 从 Steam/PC 版直接补全安卓版缺失的教学、主线、Bad End、5 篇番外及暴露模式语音（有语音台词由 7,706 句增至 **21,391 句**）。纯 Python 零第三方依赖从 `UnityPlayer.dll` 读取 FMOD 预置 Vorbis 码本头，将 `resources.resource` 中的 FSB5 Vorbis 语音**比特无损**重封装为标准 `.ogg`（新增 13,510 条语音，总计 21,091 条内嵌语音），并同步扩展 `OptionModel.smali` 音量滑块以覆盖 PC 新增角色 ID（`0`、`20–26`）。

---

## 目录结构

```text
Raging-Loop/
├── assets/
│   └── support_author.html      # 原创离线启动说明页（可随构建可选注入）
├── docs/
│   └── TECHNICAL.md             # 详细技术架构与移植原理解析
├── scripts/
│   ├── build_zh_apk.py          # 一键构建主入口（解包 → 移植 → 重打包 → 对齐 → 签名）
│   ├── datapack_embedder.py     # 可选离线数据包 ADB 提取、大小写规范化与免解压内嵌模块
│   ├── voice_porter.py          # 纯 Python PC 全语音无损提取（FSB5 → Ogg）与剧本语音对齐模块
│   ├── unity_assets.py          # 纯 Python Unity resources.assets 解析器
│   ├── dll_extractor.py         # 纯 Python .NET #US 堆字符串提取器
│   ├── script_merger.py         # 安卓骨架保留式双语剧本合并器
│   ├── image_porter.py          # UI / 背景 / 弹窗 / 缩略图尺寸与格式转换器
│   └── smali_patcher.py         # Smali 字节码与 strings.xml 补丁模块
├── requirements.txt             # Python 依赖（仅 Pillow）
├── .gitignore                   # 严格排除 APK、汉化包、解包目录与密钥
├── LICENSE                      # MIT License（仅适用于本仓库原创代码）
└── README.md
```

---

## 环境准备

1. **Python 3.10+**，安装唯一依赖：
   ```bash
   pip install -r requirements.txt
   ```
2. **Java JDK 17 / 21**（需包含 `java` 与 `keytool`）。
3. **Apktool 2.11+**：下载 `apktool.jar` 放到本地 `tools/apktool.jar`，或将 `apktool` 加入系统 `PATH`（也可通过 `--apktool-jar` 指定）。
4. **Android SDK Build-Tools**（提供 `zipalign` 与 `apksigner`）：设置 `ANDROID_HOME` / `ANDROID_SDK_ROOT` 或将其加入 `PATH`（也可通过 `--zipalign` / `--apksigner` 手动指定）。
5. **自备输入文件**（请勿提交到 Git）：
   - 安卓原版安装包：`kemco.ragingloop` v1.1.7 APK
   - PC 简体中文汉化补丁：**【黄泉汉化之宴】** 发布的汉化包目录（需包含 `ragingloop_Data/resources.assets`、`ragingloop_Data/Managed/Assembly-CSharp.dll` 与 `ragingloop_Data/StreamingAssets/ZH/`）

---

## 快速开始

```bash
python -m scripts.build_zh_apk \
  --apk "/path/to/ragingloop_1.1.7.apk" \
  --zh-pack "/path/to/【黄泉汉化之宴】レイジングループ" \
  --output "build/ragingloop_1.1.7_zh_signed.apk"
```

### 常用可选参数

| 参数 | 说明 |
| --- | --- |
| `--work-dir <dir>` | 指定解包与中间产物目录（默认 `work/`） |
| `--apktool-jar <path>` | 手动指定 `apktool.jar` 路径 |
| `--zipalign <path>` | 手动指定 `zipalign` 路径 |
| `--apksigner <path>` | 手动指定 `apksigner` 路径 |
| `--keystore <path>` | 使用自定义签名密钥库（省略时会在 `work/` 下自动生成本地测试密钥） |
| `--key-alias` / `--keystore-pass` / `--key-pass` | 自定义密钥库别名与密码 |
| `--no-support-page` | 不注入离线启动说明页，保留原始 `ConsentActivity` |
| `--data-pack <dir>` | 内置离线数据包目录（含 `sound/`、`voice/`、`OP.mp4`、`ED.mp4`、`LOOP.mp4`），构建全离线免下载 APK |
| `--pull-adb` | 通过 `adb` 直接从已连接设备/模拟器（`/sdcard/Android/data/kemco.ragingloop/files`）流式提取数据包并内置 |
| `--adb` / `--adb-serial` | 可选，指定 `adb` 可执行文件路径与设备序列号（配合 `--pull-adb` 使用） |
| `--pc-game <dir>` | 可选，指定 PC 版游戏根目录（含 `UnityPlayer.dll` 与 `ragingloop_Data/resources.resource`），无损移植 PC 全语音并补丁角色音量滑块（需配合 `--data-pack` / `--pull-adb` 内嵌进离线 APK） |
| `--pc-voice-cache <dir>` | 可选，指定提取出的 PC `.ogg` 语音缓存目录（默认 `<work-dir>/pc_voice_ogg`，重复构建时自动增量跳过） |
| `--from-decoded <dir>` | 直接复用已汉化/微调完成的 `decoded/` 目录进行重打包与内嵌数据包，跳过重新解包与脚本合并 |
| `--patch-only` | 仅执行解包与补丁移植，跳过重新打包与签名（便于二次微调） |

---

## 致谢与鸣谢

- **原作开发与发行**：[KEMCO](https://www.kemco.jp/) / dwango（《レイジングループ / Raging Loop》）
- **简体中文汉化**：**【黄泉汉化之宴】**（官方发布页：[微博原帖](https://weibo.com/2033343423/JAyi503Gv)）
  - 程序：stevenlele、纳米柚
  - 改图：豆浆、蝴蝶
  - 翻译：瑞塔、絆城、旗帜、清歌、龙、哈酱、段段子
  - 校对：龙、哈酱、白泽、旗帜、絆城、清歌、鬼男
  - 古语顾问：神经emiya

---

## 许可证

本仓库中的原创脚本、补丁代码基于 [MIT License](LICENSE) 开源。游戏原作及汉化组资源版权仍归各自权利人所有。
