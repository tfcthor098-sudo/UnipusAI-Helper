# 2026-12-14 `AnswerExecutor` 按题型拆成 mixin（整理方案 01 的 4.3）

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `d36acd8`
- **工作区状态**：
  - 代码提交：`868c8a0`、`1ca2c49`、`c6eaf39`、`92ce1d8`、`f5b0203`；
  - 本记录和文档随下一个提交；
  - 都推送到 fork。
- **记录人**：Claude

## 1. 背景与问题

方案见 [../plans/2026-12-14_cleanup-01_giant-functions.md](../plans/2026-12-14_cleanup-01_giant-functions.md) 的 4.3，执行时的偏差记在它的第 8 节。

`unipus_helper/answer_executor.py` 原来有 2345 行，一个 `AnswerExecutor` 类就有 104 个成员，录音、文本、下拉、选择、匹配全挤在同一个文件里。改某个题型的填答，要在 2000 多行里来回找。

这次只是按题型搬家，不改行为。

## 2. 设计决策

- **拆成包 `unipus_helper/executor/`，每块一个 mixin**，做法和 2026-12-10 拆 `AISolver` 一样：
  - `AnswerExecutor(ChoiceFillMixin, RecordMixin, TextMixin, MatchingMixin, DropdownMixin)`；
  - 对外仍然 `from unipus_helper.answer_executor import AnswerExecutor`；
  - `PublishAnswerExecutor` 继承关系不变，它的覆盖方法和 `super()` 调用不受影响。
- **几个方法留在本体**：
  - 其他模块按类名调用的方法：`_parse_banked_answer`、`_clean_direct_text_answer`、`_is_submit_button`、`_extract_answer_by_number`；
  - 多个题型共用的方法：`_strip_given_prefix`、`_parse_choice_letters`、`_split_numbered_answers`；
  - 答案标签与题号正则。

  这样调用方一行都不用改。
- **mixin 模块不导入 `answer_executor`**，否则会循环导入。
  - 搬出去的代码里，只有一处在方法体里按类名写了 `AnswerExecutor.xxx`：`_dropdown_display_text`。留在本体的方法里还有十几处这样的写法，保持不变。
  - 它改成了 `DropdownMixin._dropdown_display_state`，这是整个拆分里唯一的代码改动。
- **本体删掉不再用到的导入**：
  - 目的是让打在旧模块上的 patch 直接报 `AttributeError`，而不是悄悄不起作用。
  - `TTSEngine` 只出现在 `__init__` 的字符串注解里，为了 IDE 能识别，保留了导入。
- **用脚本按 AST 搬移**：
  - 每块搬完都逐成员比对源码；
  - 每块单独一个提交，出问题可以只回退那一块。

## 3. 改动清单与核心符号

| 文件 | 类 | 行数 | 内容 |
| --- | --- | ---: | --- |
| `unipus_helper/answer_executor.py` | `AnswerExecutor` 本体 | 382 | 正则、`execute()` 分派、按题号截取答案、答案文本清理、提交按钮与 `submit()`、通用答案解析；另有 `mark_whole_text_answer` |
| `unipus_helper/executor/choice.py` | `ChoiceFillMixin` | 483 | 单选、多选、排序、选词填空、填空、听力填空 |
| `unipus_helper/executor/record.py` | `RecordMixin` | 713 | 录音、朗读、词汇跟读、角色扮演、TTS、评分等待、`RECORD_*` 常量 |
| `unipus_helper/executor/text.py` | `TextMixin` | 383 | 文本写入与回读校验、写入不一致诊断、My voice PDF 上传、截断提醒 |
| `unipus_helper/executor/matching.py` | `MatchingMixin` | 129 | 匹配题、段落匹配 |
| `unipus_helper/executor/dropdown.py` | `DropdownMixin` | 341 | 下拉选择填空全部逻辑 |

**测试**

- 新增 `tests/test_executor_mixins.py`（3 项护栏），以下任一情况都会失败：
  - 本体与 mixin 同名；
  - `executor/` 下有 mixin 没接到 `AnswerExecutor` 上；
  - mixin 模块里写了 `AnswerExecutor` 或导入了 `answer_executor`。
- patch 目标改到新模块：
  - `tests/test_dropdown_select.py`：6 处 `_dismiss_open_dropdowns`、1 处 `window_guard`，改到 `executor.dropdown`；
  - `tests/test_task_safety.py`：2 处 `ActionChains`，改到 `executor.dropdown`；
  - `tests/test_text_write_fallback.py`、`tests/test_screenshot_and_timeout.py`：`time.sleep`，改到 `executor.text`。
- `tests/test_task_safety.py` 两个下拉测试去掉了 `patch.object(answer_executor, 'WebDriverWait')`：
  - 下拉和本体代码都不用这个名字，所以它原来就不起作用；
  - 在基线代码上去掉它，测试同样通过。

**文档**

- `docs/CODEBASE_GUIDE.md`：
  - 模块表；
  - 新增「AnswerExecutor 方法分布」及规则；
  - 问题定位表；
  - 测试分布。
- 方案 01 第 8 节。
- 本记录，以及 README 的快照与索引。

## 4. 验证与测试结果

- **全量单测**（设置 `UNIPUS_TEST_CHROMEDRIVER`）：
  - 基线 668 项；
  - 每块搬完后都是 671 项全部通过，新增的 3 项是护栏测试。
- **逐成员比对**（脚本比对拆分前的 `answer_executor.py` 与拆分后的本体加 5 个 mixin）：
  - 104 个成员一个不少、一个不多；
  - 除 `_dropdown_display_text` 那一行外，源码逐字一致；
  - `PublishAnswerExecutor` 的 MRO 为 `PublishAnswerExecutor → AnswerExecutor → ChoiceFillMixin → RecordMixin → TextMixin → MatchingMixin → DropdownMixin → object`。
- **故意改坏护栏**：以下 3 种改法都被测试抓到：
  - 在 `RecordMixin` 里重复定义 `_strip_given_prefix`；
  - 在 `record.py` 里写 `AnswerExecutor.RECORD_MIN_SCORE`；
  - 去掉 `RecordMixin` 基类。
- **确认 patch 打到了下拉代码**：
  - 做法：把 `executor/dropdown.py` 里的 `_dismiss_open_dropdowns` 和 `ActionChains` 临时换成一调用就报错的版本。
  - 结果：`test_dropdown_select` 21 项里打了 patch 的测试全部通过，只有没打 patch 的真实无头浏览器测试 `test_unopenable_menus_never_let_blank_page_through` 按预期碰到报错版本；`test_task_safety` 里名字含 dropdown 的 5 项全部通过。
  - 对照：把 `ActionChains` 的 patch 撤掉，那 5 项也通过，说明这些测试走的路径本来就不用 `ActionChains`。原来打在 `answer_executor` 上的 patch 同样不起作用，所以改过去前后等价。
- **重打 exe**：结果见第 6 节。
- **未运行**：真实账号实测。请各跑一个：
  - 选择或填空任务；
  - 含录音题的任务；
  - 写作题；
  - 下拉选择填空任务（如果手头有）。

## 5. 后续注意事项与待办

- **改某个题型的填答**：先看 `CODEBASE_GUIDE` 的「AnswerExecutor 方法分布」，打开对应的 mixin 文件。
  - 新方法放在所属题型的 mixin 里；
  - 多个题型共用、或要被其他模块按类名调用的方法，放在本体。
- **测试要替换全局名时**，patch 打在方法所在的 mixin 模块上。
- **mixin 里要按类名引用**，就写本 mixin 的类名，或者用 `self` / `cls`，不能写 `AnswerExecutor`（有护栏）。
- **整理方案 01 的 4.4**（`parser_strategies.py` 拆成包）还没开始，优先级最低。
- **`record.py` 仍有 713 行**：录音、朗读、词汇跟读、角色扮演是同一套录音流程，这次没有再细分。以后要改哪一块，再按 4.2 的规则先单独拆小。

## 6. 重打 exe

- **打包前**：确认 `UnipusAI-Helper-Redo-FastStartup.exe` 没在运行，备份 dist 的 `logs/` 与 `config.json` 到 `logs/dist-backup/FastStartup-logs-20261214-executor/`。
- **打包**：`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 退出码 0，「EXE 自检通过：Torch 2.15.0+cpu，Whisper 20250625」。日志在 `logs/build-20261214-executor.log`。
- **打包内容**：`build/UnipusAI-Helper/PYZ-00.toc` 里有 `unipus_helper.executor.{choice,dropdown,matching,record,text}` 5 个模块。
- **打包后**：`config.json` 与备份完全一致，`logs/` 已恢复。
- **自检**：`--smoke-test` 退出码 0，stderr 为空。
- **说明**：自检不会真正作答，各题型的填答行为要靠真实账号实测确认。
