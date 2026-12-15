# 2026-12-15 新版播放器：任务范围失败诊断、学习规则弹窗补关、媒体关联误判

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `03d5693`
- **工作区状态**：代码已提交 `c684286`
- **记录人**：Claude

## 1. 背景与问题

日志 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-15_20-26-10.log`（备份在 `D:\tmp_unipus_backup_20261215_publishscope\logs\`）：勾选 8 项新版 ipublish（course-v3）任务，全部「未确认」。分三类：

| 任务 | 现象 |
|---|---|
| 1、2：Unit 1 / Unit 3 `Viewing and synthesizing`（低分重做） | 30 秒内「无法定位内容 iframe」 |
| 3~6：Unit 3 `Language in use`（低分重做）、Unit 4 `Learning objectives` / `Setting the scene` / `Activating subject knowledge` | 30 秒内「找不到当前任务正文锚点: <锚点>」 |
| 7：Unit 4 `Pre-viewing` | 范围正常，填空题组「找不到可明确关联到本题组的音视频」 |
| 8：Unit 4 `Viewing and synthesizing` | 播完 9 段媒体（288.75 秒视频 + 8 段 1.0~2.53 秒音频）后「同一任务内有多个候选媒体」 |

## 2. 根因与处理

- **第 8 项（已确认）**：`_publish_task_fill_media` 把时长 > 2 秒的媒体都当听力材料。12 月 8 日的页面快照 `_debug/page_score_probe.json` 显示该任务的 Word bank 里每个词都有发音音频，最后一段 2.53 秒，和视频一起成了两个候选。改为时长 > `PUBLISH_MIN_MATERIAL_SECONDS`（10 秒）才算材料；**时长未知（没播过）的仍按材料算**，宁可报歧义也不漏判（原来未知时长默认 3 秒，也是算材料）。
- **第 7 项（已确认）**：`_publish_fill_source` 用 `\b(?:viewing|listening)\b` 匹配任务标题强制要求音视频，`Pre-viewing` 里 `-` 后面是单词边界，也被匹配上。改成 `(?<!pre-)\b(?:viewing|listening)\b`。日志里这个任务没有播放任何媒体，说明页面本来就没有材料。说明文字（`requires_media`）要求看/听时仍会拦下。
- **第 1~6 项（根因未确认）**：
  - 新版流程代码自 12 月 8 日（同一门课 `Language in use` 等任务范围都确认成功）以来没有逻辑改动（只有拆分搬家）。对比 12 月 8 日日志，「内容标识」与「启用专用适配流程」同样在同一秒，所以今天的 `86a0062`（内容标识不等待）不是原因。
  - 有一处差别：12 月 8 日几乎每个任务都打印「已关闭「本单元学习规则」弹窗」，今天一次都没有。`dismiss_rules_popup` 只在流程开头调用一次，弹窗晚出现就不会再关。
  - 尝试用无头探针（`_debug/probe_publish_scope.py`，只读）登录真实账号看 DOM：保存的会话没能复用，SSO 页停 120 秒超时，两次都失败，没有继续尝试，**没有拿到实时 DOM**。
  - 处理：① `_publish_prepare_scope` 等待期间每 2 秒补调一次 `dismiss_rules_popup`（弹窗不在时只是一次只读查找）；② 失败时（非停止、非登录失效）打印并记录一行「任务范围现场诊断」，由新增的 `PublishTaskScope.diagnose` 只读采集：顶层 `readyState`、学习规则弹窗是否可见、所有 iframe（id、host+路径、锚点前缀、尺寸）；找到内容 iframe 时再进 iframe 看章节路径与 src 是否一致（`samePath`）、锚点能否按 id 找到（`byId`）、`data-lexical-node-anchor` 数、标题数、题组数、与任务名同名的标题及其锚点（`titleHits`）、前 6 个标题。
  - 没有做「锚点找不到就按标题匹配」的兜底：同一章节里 `Technical vocabulary` 这类标题会出现两次，内容若懒加载，「唯一」判断不可靠，可能答到别的任务，等诊断结果出来再定。

## 3. 改动清单与核心符号

- `unipus_helper/solver/publish_flow.py`：`_publish_prepare_scope`（补关弹窗、失败诊断）；新增常量 `PublishFlowMixin.PUBLISH_MIN_MATERIAL_SECONDS = 10`，`_publish_task_fill_media` 用它；`_publish_fill_source` 标题正则排除 `pre-`。1257 行（预算 1333）。
- `unipus_helper/publish/frame.py`：`PublishTaskScope.DIAG_TOP_JS`、`DIAG_FRAME_JS`、`PublishTaskScope.diagnose()`（出错时返回 `diag_error=…`，结束后切回顶层文档）。
- 测试：
  - `tests/test_publish_transcript_fill.py` 新增 3 项：视频 + 2.53 秒发音音频正常提交且不读音频；有未播放（时长未知）的第二个媒体仍报歧义；`Pre-viewing` 无媒体不拦、`Viewing and synthesizing` 无媒体仍拦。
  - 新增 `tests/test_publish_scope_diag.py`：离线 3 项（找不到 iframe 时 10 秒内补关弹窗 3~6 次、打印诊断行；停止时不诊断；补关弹窗抛异常不影响等待）；无头 Chrome 2 项（无 iframe + 规则弹窗 → `modal=1 iframes=0 frame=none`；iframe 锚点缺失但有同名标题 → `anchor=ZZZ byId=0`、`samePath=1`、`titleHits=['H2:AAA']`，结束后回到顶层）。

## 4. 验证与测试结果

- 定向：`tests.test_publish_transcript_fill`（12 项）、`tests.test_publish_scope_diag`（5 项，含 2 项无头 Chrome，确认实际运行）通过。
- 反证：把阈值改回 2、标题正则去掉 `(?<!pre-)` → 新增的两项媒体用例失败，恢复后通过。
- 全量：设置 `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`，`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **824 项通过**（原 816 + 新增 8）。改动文件全为 LF。
- 打包：打包前确认打包版没在运行，把 `config.json` 与 `logs\`（34 项）备份到 `D:\tmp_unipus_backup_20261215_publishscope\`；`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 构建成功、EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625）；`config.json` 与备份 SHA-256 一致，`logs\` 已从备份补回（34 项）；读包确认 `publish_flow`（`PUBLISH_MIN_MATERIAL_SECONDS`）、`frame`（`DIAG_FRAME_JS`）是新代码。
- **未运行**：真实账号重跑这 8 项（无头探针登录未成功，iframe/锚点两类失败的根因未在真实页面确认，补关弹窗是否就能解决也未验证）。

## 5. 后续注意事项与待办

- **请用新包重跑这 8 项**，重点看：
  1. 第 7、8 项应不再「待人工确认」，而是正常作答提交（第 8 项会读视频字幕或转写）。
  2. 若中途出现「已关闭「本单元学习规则」弹窗」后任务范围确认成功，说明就是弹窗晚出现导致的。
  3. 若仍「无法确认当前任务范围」，把紧跟着的「任务范围现场诊断：…」整行发回。判读：`iframes=0`/`frame=none` → 外壳没创建内容 iframe（看 `modal=`）；有 iframe 但 `samePath=0` → iframe 里显示的是别的章节；`samePath=1 byId=0` 且 `lexAnchors` 很少 → 内容懒加载/没渲染完；`titleHits` 有唯一结果 → 可以考虑按标题兜底。
- 探针 `_debug/probe_publish_scope.py`（未跟踪）登录失败可能已让打包版保存的登录会话失效，下次启动若要求重新登录属正常（程序会用账号密码登录）。
