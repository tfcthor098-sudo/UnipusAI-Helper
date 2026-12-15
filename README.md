<h1 align="center">UnipusAI-Helper</h1>

<p align="center">
  <img src="docs/images/1.png" alt="UnipusAI-Helper 桌面工作台" width="900" />
</p>

<p align="center">
  基于 Selenium、PySide6 / QML 与 OpenAI 兼容接口的 U 校园 AI 版自动化学习辅助工具
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/version-3.9.20-2561C7">
  <img alt="Python" src="https://img.shields.io/badge/python-3.9+-3776AB">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-555555">
  <img alt="Browser" src="https://img.shields.io/badge/browser-Edge%20%7C%20Chrome-43B02A">
  <img alt="AI" src="https://img.shields.io/badge/api-OpenAI%20Compatible-111111">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-AGPLv3-blue.svg"></a>
</p>

<p align="center">
  <a href="#特性">特性</a> ·
  <a href="#支持题型">支持题型</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#配置说明">配置说明</a> ·
  <a href="#使用指南">使用指南</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="#更新日志">更新日志</a>
</p>

---

## 特性

- **原生桌面工作台**：基于 PySide6 / Qt Quick（QML），集中查看课程进度、任务状态、得分与运行日志，内置配置编辑器、手动 API 连通性检测与一键重启浏览器。
- **双代播放器适配**：同时兼容旧版（`course-v2`）与新版 ipublish（`course-v3`）教材页面，支持自动提交与低于达标分自动重做。
- **默认纯 AI 作答**。AI 根据题目和可用的原文、字幕或转写作答；低分重做前会先查看当前任务结果页上平台明确展示的正确答案，并在识别到时仅作为本次答题的参考。手动开启实验性官方答案接口后，客观题优先使用题库答案，未命中和主观题由 AI 作答。
- **音视频转写与口语录音**：通过本地 Whisper 转写听力与视频材料作为答题上下文；跟读题借用题目原声虚拟麦克风注入，主观口语题支持 AI 写稿 + TTS 合成语音作答；可选开启识图模式处理带图题目。
- **灵活调度与任务筛选**：支持扫描全部单元、扫描当前单元或直接处理当前页面；默认勾选未完成必修，支持关键词搜索、状态筛选与排除不计分任务，并提供实验性的三档跟读/录音自动跳过。
- **我的作业（实验性）**：「扫描我的作业」读取「我的作业」的待作答、批阅中、已批阅三个列表，已批阅的作业同时读取分数（勾选后点「重新查分」可再读一次）；待作答的作业勾选后与教材任务一同处理；复用旧版题目解析与 AI 作答。**作答完毕后不自动提交**：作答页保持打开，请在浏览器中核对答案后手动点击「提交」（作业只能提交一次，扫描后默认不勾选）。
- **断点续跑**：每完成一项自动取消勾选并更新状态；手动停止后保留剩余选择，再次开始即可继续处理。

---

## 支持题型

| 类别 | 已适配题型 | 处理方式 |
| --- | --- | --- |
| 客观选择与判断 | 单选、多选、判断、独立单元测试 | 自动解析题干与选项并点击作答 |
| 填空与词汇 | 普通填空、选词填空、下拉填空、首字母搭配填空、中文括注填空 | 自动读取同题组学习材料 / 词汇表作为上下文，扣除题面已给首字母前缀并分批作答 |
| 匹配与排序 | 人物 / 段落信息匹配、拖拽排序、React Flow 连线匹配 | 自动识别顺序与对应关系，模拟点击或拖拽完成 |
| 阅读与主观写作 | 阅读问答、翻译、写作、看视频写 Summary、讨论区发帖、自评量表 / 清单 | 结合阅读正文或音视频转写上下文生成答案并写入 |
| 音视频与口语录音 | 纯音视频学习、词汇卡 / 句子 / 段落跟读、主观口语录音、分页 / 带图口语题 | 完整播放音视频记录进度；跟读题注入原声、主观题通过 TTS 合成注入麦克风；带图题开启 `screenshot` 后交由多模态模型处理 |

> [!NOTE]
> **暂需手动处理的特殊题型**：AI 实时口语对话、附件 / 作品上传、部分小组讨论等任务会在日志中提示跳过，请在平台内手动完成。

---

## 快速开始

### 环境要求

- **操作系统**：Windows 10 / 11（主支持）、macOS（Apple Silicon / Intel 均可）
- **Python**：3.9 及以上（推荐 3.10–3.13）。
- **浏览器**：Microsoft Edge 或 Google Chrome。
- **FFmpeg**：用于本地音频转写。Windows 首次运行环境检查时可自动下载安装（约 130 MB）；macOS 需通过 Homebrew 安装。
- **大模型 API**：默认答题模式需要配置 OpenAI 兼容接口。未配置时，需 AI 作答的任务会跳过并保留未完成状态。


### Windows

**使用 EXE（推荐）**：打开 `dist\UnipusAI-Helper\`，双击 `UnipusAI-Helper.exe`。无需安装 Python，也不用打开命令提示符。移动程序时请保留同目录下的 `_internal` 文件夹，不要只移动 EXE。没有 `config.json` 时，首次启动会弹出配置窗口，后续可在工作台「配置」页面修改设置。电脑需要安装 Edge 或 Chrome，并安装 FFmpeg 以使用音频转写。首次语音转写时会下载并缓存 Whisper 模型。

请将程序放在可写入的文件夹内，配置和日志会保存在这里；Whisper 模型使用用户缓存目录。若需分享给他人，请只复制 EXE 和 `_internal`，不要共享可能包含账号、API 密钥或个人记录的 `config.json`、缓存及日志。

**从源码构建 EXE**：安装 64 位 Python 3.10–3.13 和 Windows SDK 运行环境，然后在 PowerShell 执行：

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1
```

首次构建会安装 CPU 版 PyTorch 和 PyInstaller。构建产物位于 `dist\UnipusAI-Helper\`，双击其中的 `UnipusAI-Helper.exe` 启动。程序文件夹包含运行所需的 PyTorch 库，发布包较大。

如果缺少浏览器或 FFmpeg，EXE 会显示图形修复选项。源码方式仍可直接通过 Python 启动：

```powershell
git clone https://github.com/YSJohnson/UnipusAI-Helper.git
cd UnipusAI-Helper
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe UnipusAI_Helper.py
```

已安装 [uv](https://docs.astral.sh/uv/) 的用户，也可以在现有 `.venv` 中快速安装依赖并检查兼容性：

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip check --python .venv\Scripts\python.exe
```

### macOS

先通过 Homebrew 安装运行依赖：

```bash
brew install ffmpeg                     # 语音转写需要
brew install --cask microsoft-edge      # 默认浏览器；使用 Chrome 可改为 google-chrome
```

克隆仓库后，任选以下一种方式启动：

- **方式一（推荐，使用辅助脚本自动初始化 `.venv` 并启动）**：

  ```bash
  git clone https://github.com/YSJohnson/UnipusAI-Helper.git
  cd UnipusAI-Helper
  bash scripts/UnipusAI-Helper.command
  ```

  也可以在访达中直接双击 `scripts/UnipusAI-Helper.command`。首次双击若提示「无法打开」，请右键选择「打开」，或在终端补上执行权限：`chmod +x scripts/UnipusAI-Helper.command`。

- **方式二（手动创建虚拟环境并运行）**：

  ```bash
  git clone https://github.com/YSJohnson/UnipusAI-Helper.git
  cd UnipusAI-Helper
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
  .venv/bin/python UnipusAI_Helper.py
  ```

### 更新项目

本地 `config.json` 已被 `.gitignore` 忽略，拉取更新不会覆盖你的本地配置：

```powershell
# Windows
git pull
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```bash
# macOS
git pull
.venv/bin/pip install -r requirements.txt
```

### 启动参数

如果环境已配置完成但因检测误判无法启动，可附加 `--skip-check` 跳过启动前环境检查：

```powershell
.venv\Scripts\python.exe UnipusAI_Helper.py --skip-check
```

---

## 配置说明

项目使用根目录下的 `config.json` 保存本地配置（已加入 `.gitignore`，请勿泄露或提交到公共仓库）。

- **首次启动**：若不存在 `config.json`，程序会自动弹出图形化配置窗口，大模型接口等均可按需选填，保存后进入工作台；关闭窗口则退出。
- **后续修改**：在工作台左侧栏点击 **「配置」** 即可随时修改，保存后**重新启动程序生效**。
- **账号管理**：程序启动后不再自动登录，默认显示左侧栏的 **「账号管理」** 页。可在这里添加、编辑、删除多个 U校园 账号（只保存账号、密码和备注），选择其中一个后点击 **「登录该账号」**，程序才按该账号启动课程浏览器并登录；登录成功后自动切到「课程任务」。切换账号会重启课程浏览器，每个账号使用独立的浏览器配置目录保留各自的登录会话。账号保存在 `%LOCALAPPDATA%/UnipusAI-Helper/accounts.json`，重新打包不会丢失；旧版 `config.json` 里的 `username` / `password` 会在首次启动时自动导入一次。

完整配置模板：

```json
{
  "username": "",
  "password": "",
  "url": "https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome",
  "api_key": "",
  "base_url": "",
  "model": "",
  "max_tokens": 32768,
  "temperature": 0.3,
  "record_score_threshold": 70,
  "score_threshold": 80,
  "skip_record_mode": "off",
  "token_full": "",
  "debug_mode": false,
  "tts_engine": "auto",
  "tts_voice": "",
  "tts_proxy": "",
  "screenshot": false,
  "answer_api_enabled": false,
  "study_pacing_enabled": false,
  "reading_speed_wpm": 220,
  "typing_speed_cpm": 180,
  "browser": "edge"
}
```

### 账号字段（旧版兼容）

| 字段 | 说明 |
| --- | --- |
| `username` | 旧版的登录账号；现在仅在首次启动时导入「账号管理」，之后请在「账号管理」中维护 |
| `password` | 旧版的登录密码；同上 |

### 大模型 API 配置

使用 AI 作答时，请完整填写以下 3 项。手动启用官方答案接口后，可以留空并仅处理题库覆盖的客观题。

| 字段 | 说明 |
| --- | --- |
| `api_key` | 大模型接口密钥 |
| `base_url` | OpenAI 兼容接口地址，例如 `https://api.deepseek.com/v1`、`https://api.siliconflow.cn/v1`、`https://api.moonshot.cn/v1` |
| `model` | 对应接口支持的模型名称 |

<details>
<summary><b>展开查看进阶与可选配置</b></summary>

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `url` | U 校园 SSO 地址 | 登录入口，留空或保持默认即可 |
| `max_tokens` | `32768` | 最大输出 token 数；代码层下限为 `32768`（避免推理型模型思考耗尽预算），若接口不支持会自动减半重试 |
| `temperature` | `0.3` | 生成温度（`0–2`），保持默认即可 |
| `record_score_threshold` | `70` | 录音、朗读及 My Voice 题型的自动重做达标分（`0–100`）；低于该分数时自动重做 |
| `score_threshold` | `80` | 其余题型的自动重做达标分（`0–100`）；低于该分数时自动重做 |
| `skip_record_mode` | `"off"` | **[实验性]** 自动跳过跟读/录音任务：`off`（不跳过）/ `follow_aloud`（仅跳过词汇/句子/段落跟读、角色扮演与配音，保留自由口语）/ `all`（跳过全部录音题）；跳过的任务取消本次勾选并保留未完成状态 |
| `browser` | `"edge"` | 浏览器后端：`edge` / `chrome`。环境检查、driver 启动与缓存目录均跟随此值；Chrome 仅检测提示，需自行安装 |
| `screenshot` | `false` | 是否将题目截图发送给模型；带图口语 / 听力题需开启并搭配支持识图的模型（会增加 token 消耗） |
| `tts_engine` | `"auto"` | 主观录音题语音合成后端：`auto`（默认，优先 `edge` 失败回退 `sapi`）/ `edge` / `sapi`（Windows 离线）/ `off` |
| `tts_voice` | `""` | TTS 音色名称；留空使用默认英语音色（`en-US-AriaNeural` 或系统英语语音） |
| `tts_proxy` | `""` | `edge-tts` 需要代理时填写，例如 `http://127.0.0.1:7890`；离线 `sapi` 无需配置 |
| `token_full` | `""` | 认证兜底；支持旧版完整 `__token` JSON 或 U 校园 5.0 的 JWT，正常登录时留空 |
| `answer_api_enabled` | `false` | 默认使用纯 AI 作答。设为 `true` 后，客观题优先使用实验性官方答案接口 |
| `study_pacing_enabled` | `false` | 是否启用阅读等待和逐字输入节奏（默认关闭） |
| `reading_speed_wpm` | `220` | 阅读速度，英文按词/分钟、中文按字/分钟估算；范围 `30–600`，单篇材料等待最多 5 分钟 |
| `typing_speed_cpm` | `180` | 填空和文本输入速度，按字符/分钟逐字输入；范围 `30–600`，可随时停止 |
| `debug_mode` | `false` | 是否开启调试日志 |

</details>

---

## 使用指南

1. 完成基础配置并启动主程序，等待环境检查通过。
2. 程序会自动拉起浏览器并执行登录流程；如遇到验证码或人机验证，请在浏览器中手动完成。
3. 工作台右上角显示 **「就绪」** 即表示登录成功；若配置了大模型接口，可在右上角手动点击 **「测试接口」** 检查连通性。

![工作台就绪状态](docs/images/2.png)

4. 在浏览器中进入 `我的课程` → 选择目标课程，打开展示教程目录的页面。

![U 校园教程目录页面](docs/images/5.png)

5. 点击工作台顶部 **「扫描全部单元」** 读取整本教材任务（默认勾选**未完成必修**）；若只需处理浏览器当前所在单元，点击 **「扫描当前单元」**；如需跳过不计分任务，可勾选右下角 **「排除不计分题目」**。

6. 点击 **「开始处理」** 批量作答，启动后会自动切换到 **「运行日志」**。每完成一项会自动取消勾选并更新状态与得分；点击 **「停止处理」** 会保留剩余勾选，再次开始即可断点续跑；手动停止或出错时停留在日志页方便排查。

7. 如需直接处理单个页面，可手动在浏览器中打开目标题目（新版播放器滚动到对应题组即可），点击顶部 **「处理当前页」** 并确认；正常完成后同样会自动返回任务列表。

在任务列表点击 **「题目详情」**，可以查看批量处理中识别到的题号、题干和填写或提交状态。只确认了填写、尚未确认提交的题不会算作已完成；只扫描课程目录也不会推断逐题进度。

任务列表的成绩在扫描课程和处理结束后从平台学习记录同步；单元测试也会在结果页退出前读取最终得分。没有数字成绩时，悬停分数栏或打开「题目详情」可查看具体原因。缺分原因码和课程位置也会记录到 `logs/score_diagnostics.log`（重启后保留，按大小轮转），可按任务名或原因码搜索。平台延迟出分时，可稍后重新扫描课程，无需重做题目。

![单页题目作答示例](docs/images/7.png)

8. 作答完成后程序会在延迟数秒后自动提交。运行日志提示 **「已自动提交」** 即提交成功；若页面按钮结构特殊未命中，日志会提示 **「请手动提交」**。

![自动提交后的答题小结](docs/images/3.png)

---

## 常见问题

**部分教材或题型不适配 / 遇到异常怎么办？**

U 校园覆盖的教材版本较多，不同课程的页面结构与题型差异较大，适配仍在持续完善中。遇到跳过、填不进去、提交失败或程序报错时，欢迎通过 Issue 反馈，也欢迎提交 PR 一起完善。

**为什么 AI 做的个别题目分数偏低？**

部分题目强依赖前文、图片或听力材料等上下文。新版播放器的普通音视频填空在 AI 作答时优先读取字幕，没有字幕才转写。只有题组内的媒体或同一任务内可唯一定位的前置媒体才会用作本组材料；缺少原文或任一空未通过原文核验时，题目详情会显示「待人工确认」，不自动提交。原文核验不是平台判分。其他题型上下文不完整时，可以检查是否需要开启 `screenshot`（带图题）；反馈时请附教材名称、单元任务点、题型截图和运行日志。

**如何离线测试目标分，以及自动跳过跟读任务？**

> [!NOTE]
> 以下两项配置目前为**实验性功能**（默认关闭，尚未覆盖所有教材实机验证），如在具体课程中遇到异常或误判，欢迎携带日志提交 Issue 反馈。

- **正式作答不再控分**：旧配置中的 `target_accuracy` 会被忽略；`score_threshold` 和 `record_score_threshold` 只用于检查已取得的平台分数，不是目标分或保底分。
- **离线模拟**：在项目根目录运行 `.venv\Scripts\python.exe scripts\simulate_score.py scripts\score_fixture.example.json --target 90`。模拟器只读取本机测试数据，仅改动有已核验答案、明确分值及备选项的单选题的模拟答案，不改填空，也不联网或提交。目标不可达时输出相邻可达分数，不硬凑目标。
- **自动跳过跟读/录音（`skip_record_mode`）**：默认 `off`（不跳过），可设为 `follow_aloud`（仅跳过词汇/句子/段落跟读、角色扮演与视频配音，保留自由口语录音）或 `all`（跳过全部口语/录音题）。纯跟读任务跳过后会取消本次勾选并保留“未完成”状态，继续处理剩余任务；混合页面会跳过其中的跟读小题并继续提交其他题型。

**如何切换答题模式？**

默认使用纯 AI 作答。如果旧配置显式开启了官方答案接口，可在「配置」窗口取消勾选 **「启用官方答案接口（实验性）」**，或将 `config.json` 中的 `answer_api_enabled` 设为 `false` 后重启。手动打开题库后，如果未命中、请求异常或缺少 `pycryptodome`，需要作答的题目将交给 AI。未配置 AI 时，助手会跳过需要 AI 作答的任务，并保留未完成状态。

**带图口语题或听力图片题答不出来怎么办？**

请在配置中将 `screenshot` 设为 `true`（或在「配置」窗口勾选“识图模式”），并换用支持视觉理解的多模态模型，保存后重启程序。注意开启识图会发送页面截图，token 消耗会相应增加。

**录音题没有声音，或 `edge-tts` 提示 403 / 连接失败怎么办？**

1. 确认已更新依赖，保证 `edge-tts >= 7.3.1`（旧版本会触发接口 403）。
2. 如网络访问微软语音服务受限，可在配置中填写 `tts_proxy`（例如 `http://127.0.0.1:7890`）。
3. Windows 用户也可以直接将 `tts_engine` 设为 `sapi`，使用系统自带语音离线合成。

**首次处理听力 / 视频题等待时间较长正常吗？**

正常。首次遇到需要语音转写的题目时，程序会自动下载并加载本地 Whisper `base` 模型（约 140 MB），受网络与设备性能影响需要一定时间；下载完成后会保存在本地缓存中，后续处理会明显加快。

**启动时为什么能跳过登录？想退出登录怎么办？**

程序优先使用本地缓存的浏览器驱动，只有缓存缺失或浏览器升级后才联网解析。登录成功后，U 校园的登录 cookie 会保存到 `%LOCALAPPDATA%\UnipusAI-Helper\browser_profile\`（按浏览器和账号分开），下次启动会直接复用；会话过期或失效时自动改用账号密码登录。浏览器驱动缓存在同一目录下的 `selenium_cache\`。这两项都不在程序文件夹里，重新打包或替换程序文件夹后依然有效。`browser_profile\` 包含登录凭据，请勿分享。想清除登录状态，关闭程序后删除该文件夹即可。

**为什么使用 Selenium 模拟浏览器操作，而不是直接调用接口上报进度？**

直接上报进度虽然更快，但平台可能存在风控与检测机制，面临更高的账号与合规风险。本项目通过 Selenium 尽量按照平台原有的学习与作答流程交互，速度相对慢一些，但更稳妥、可控。另外，选用响应速度较快的模型整体体验会更流畅。推荐deepseek-flash。

**为什么 EXE 需要和 `_internal` 一起保留？**

当前 Windows 构建产物是程序文件夹，而不是单文件安装包。`_internal` 包含界面、Python 运行环境及 Whisper、PyTorch 等依赖，所以程序文件夹较大。构建方法见上方的 Windows 说明。

---

## 项目目录结构

```text
UnipusAI-Helper/
├── UnipusAI_Helper.py          # 主程序入口与作答核心逻辑
├── config.example.json         # 配置模板
├── requirements.txt            # Python 依赖清单
├── README.md                   # 项目说明
├── CHANGELOG.md                # 完整更新日志
├── LICENSE                     # AGPLv3 协议
├── unipus_helper/              # 业务模块与原生界面
│   ├── transcript_fill.py      # 音视频填空逐空原文核验
│   ├── answer_api.py           # 官方答案接口获取与本地缓存
│   ├── audio_recognizer.py     # 本地 Whisper 音频转写
│   ├── browser.py              # Edge / Chrome 后端检测与启动
│   ├── environment_checker.py  # 运行环境与 FFmpeg 检查
│   ├── course_catalog.py       # 课程目录扫描
│   ├── record_skip.py          # 跟读/录音任务三档跳过策略
│   ├── task_grading.py         # 计分状态识别与筛选
│   ├── workbench_controller.py # 任务状态、调度与日志管理
│   ├── native_ui.py            # Python / QML 桥接与配置保存
│   ├── paths.py                # 项目与资源路径解析
│   └── qml/                    # Qt Quick / QML 界面、主题与图标
├── scripts/                    # macOS 快捷启动脚本
└── docs/images/                # README 界面与流程截图
```

---

## 更新日志

近期版本摘要（完整记录见 [CHANGELOG.md](CHANGELOG.md)）：

- **v3.9.20（2026-11-30）**：全面解决浏览器切后台/最小化节流与断联问题（issue #79、PR #81），并修复多教材扫描、分数误判、词汇跟读翻页与内嵌下拉多空作答（PR #76、#77、#80）：新增后台防休眠参数、CDP 焦点与活跃生命周期保活、可见性/窗口 `blur` 守卫、最小化 `requestAnimationFrame` 定时器垫片、`AudioContext` 自动恢复及确认弹窗零矩形/超时宽限兜底；支持任务断窗自愈与连续超时熔断，修复 `course-v3` 计分与瞬态状态等待、页面分数导航误匹配及下拉多空字母选项映射。
- **v3.9.19（2026-11-27）**：修复长文本框不自动聚焦输入与视频任务重复播放问题（issue #75），并补齐新版单元测试选词填空与翻译题型适配（issue #74）：改为瞬时滚动并校验焦点与清空状态、超 120 字改用原生 setter 快速写入、失败时输出长度/maxlength/焦点诊断；为视频预处理增加一次性完成标记以消除重复播放。
- **v3.9.18（2026-11-26）**：修复批量切换 Unit 超时与长文本提交确认超时（issue #73）：支持课程目录慢加载自动重载与完整状态诊断、同模板 Unit 切换防超时、长文本 iCorrect 异步评测延长等待至 60s、弹窗容器化分类处理及 My voice 附件上传完成校验。
- **v3.9.17（2026-11-26）**：新增实验性官方答案接口（`answer_api_enabled`，默认开启），客观题优先直填平台答案并跳过不必要的原文读取与音频转写、支持与 `target_accuracy` 配合控分；大模型 API 改为可选（未配置时需 AI 任务自动跳过），右上角模型检测改为手动触发。

---

## 致谢

- 感谢开源社区提供的优秀工具与生态。
- 感谢 [UnipusAI](https://github.com/Zzj-klwgxdz/UnipusAI) 项目作者 [Zzj-klwgxdz](https://github.com/Zzj-klwgxdz)，本项目早期借鉴了其解析器框架思路与登录认证状态处理机制。
- 感谢 [MyUserScripts](https://github.com/SSmJaE/MyUserScripts)（[SSmJaE](https://github.com/SSmJaE)）与 [UnipusHelperPro](https://github.com/Duster-Cule/UnipusHelperPro)（[Duster-Cule](https://github.com/Duster-Cule)，MIT License © 2025 Duster-Cule），本项目官方答案接口的解密与认证方案参考了上述开源项目的公开思路。
- 感谢 [TG 小树屋](https://t.me/xiaoshuwu/9057) 对本项目的推荐。
- 感谢所有提交 Pull Request、反馈未适配教材与协助复现验证的社区贡献者。

<a href="https://github.com/YSJohnson/UnipusAI-Helper/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=YSJohnson/UnipusAI-Helper" alt="Contributors" />
</a>

---

## 🌟 Star History

如果这个项目对你有帮助，欢迎点一个 Star 支持一下！这对我非常重要！

[![Star History Chart](https://api.star-history.com/svg?repos=YSJohnson/UnipusAI-Helper&type=Date)](https://www.star-history.com/#YSJohnson/UnipusAI-Helper&Date)

---

## License

本项目采用 **GNU Affero General Public License v3.0 (AGPLv3)** 开源协议，详见 [LICENSE](LICENSE)。  
你可以自由使用、修改和分发本项目，但任何修改版或衍生作品必须以相同的 AGPLv3 协议开源；即使作为网络服务运行（SaaS），也必须向用户公开完整的源代码。

> [!WARNING]
> 本项目仅用于 Python 自动化、Web 页面交互、语音识别与大模型接口接入的学习研究。请遵守学校、课程平台及相关法律法规，切勿将其用于违反平台规则或影响教学公平的用途。
