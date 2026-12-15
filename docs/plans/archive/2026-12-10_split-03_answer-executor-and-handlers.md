# 拆分 UnipusAI_Helper.py（第 3/4 步）：答题执行、Publish（新版课程）、内容处理器与提交辅助函数

- **日期**：2026-12-10
- **前置条件**：[第 2 步](2026-12-10_split-02_parsing-prompt-ai.md) 已完成并提交
- **系列**：[第 1 步](2026-12-10_split-01_runtime-and-login.md) → [第 2 步](2026-12-10_split-02_parsing-prompt-ai.md) → 第 3 步（本文）→ [第 4 步](2026-12-10_split-04_aisolver.md)

> **开工前先读第 1 步方案的第 2 节「通用规则」**，本文不重复。

---

## 1. 本步范围

写方案时这一段在主模块的第 5335~10870 行，共约 5500 行；`REDO_LABELS` 和 `PAGE_SCORE_JS` 已在第 2 步挪走。挪完后主模块只剩 `AISolver` 和入口。

行号只供参考，动手前用 `grep -n` 按符号名重新定位。

## 2. 目标模块与搬运清单

**建议分三次提交**：3A 答题器，3B Publish，3C 内容处理器和辅助函数。

### 3A：传统课程答题器
| 新模块 | 挪入的符号 |
| --- | --- |
| `unipus_helper/answer_executor.py` | `AnswerExecutor`（5335，约 2155 行） |

- `AnswerExecutor` 超过 2000 行。本步**只整体挪走，不拆类**，以免改变方法解析顺序；以后需要时再按题型拆成 mixin（参照第 4 步的做法）。
- `PublishAnswerExecutor` 继承 `AnswerExecutor`，所以 3A 必须先于 3B 完成。

### 3B：Publish（ucontent 新版课程）
| 新模块 | 挪入的符号 |
| --- | --- |
| `unipus_helper/publish/frame.py` | `PublishPlayer`（7490）、`_get_publish_iframe_depth`/`_set_publish_iframe_depth`（7588~7612）以及它们读写的模块级变量、`PublishFrameContext`（7613）、`PublishTaskScope`（7678） |
| `unipus_helper/publish/parser.py` | `PublishQuestionParser`（7787，约 633 行） |
| `unipus_helper/publish/executor.py` | `PublishAnswerExecutor`（8420，约 979 行） |
| `unipus_helper/publish/__init__.py` | 留空，或只做简单的再导出 |

- **iframe 深度状态**：`_get_publish_iframe_depth`/`_set_publish_iframe_depth` 读写的是模块全局变量。先 grep 出主模块里所有直接读写这个变量的地方（不只是这两个函数），包括 `AISolver` 里的。所有访问都要改成调用这两个函数，或者统一放到 `publish/frame.py` 里，**确保整个程序只有一份状态**。这是本步最大的风险点。
- `PublishFrameContext` 可能被 `AISolver`、`PublishAnswerExecutor`、`PublishQuestionParser` 同时使用（见第 3 节）。

### 3C：内容处理器与提交辅助函数
| 新模块 | 挪入的符号 |
| --- | --- |
| `unipus_helper/content_handlers.py` | `ContentHandler`（9399）、`DiscussionBoardHandler`（9410）、`AudioHandler`（9590）、`SelfCheckHandler`（9654）、`VideoHandler`（9713，约 719 行）、`FlashcardHandler`（10432） |
| `unipus_helper/answer_prefetch.py` | `AnswerPrefetch`（10551） |
| `unipus_helper/page_waits.py` | `_format_webdriver_error`（10592）、`_SsoRedirectError`（10614）、`_wait_for_unit_container`（10618）、`_dismiss_known_info_overlays`（10682）、`_install_submit_network_hook`（10704）、`_read_submit_network_state`（10799）、`_read_submit_progress_toast`（10819）、`_describe_submit_timeout_state`（10837） |

- `tests/test_sso_relogin.py` 有 `from UnipusAI_Helper import AISolver, PopupWatcher, _SsoRedirectError, _wait_for_unit_container`，靠转发导入继续可用。

## 3. 测试里的 patch 规则（本步重点）

**原则：patch 的 target 是「调用方」所在的模块，不是被 patch 的对象定义在哪里。**

例如 `_wait_for_unit_container` 挪到 `page_waits` 以后，如果调用它的是还在主模块里的 `AISolver`，那么 `patch.object(app, '_wait_for_unit_container')` **仍然有效**，因为 `AISolver` 通过主模块的名字（转发导入）查找它。这类 patch 本步不改，等第 4 步 `AISolver` 挪走时再改。反过来，如果调用方已经挪到新模块，就必须改。

写方案时已知的相关 patch：
- `patch('UnipusAI_Helper.PublishFrameContext...')`（13 处）：先确认写法是**替换名字**（`patch('UnipusAI_Helper.PublishFrameContext')`）还是**改类属性**（`patch('UnipusAI_Helper.PublishFrameContext.某方法')`）。改类属性的不受影响；替换名字的要看被测代码是 `AISolver`（还在主模块，不改）还是 Publish 答题器、解析器（改成 `unipus_helper.publish.executor.PublishFrameContext` 等）。同一条测试同时经过两边时，两边都要 patch。
- `patch('UnipusAI_Helper.PublishPlayer.reset')`、`patch.object(helper.PublishPlayer, ...)`、`patch.object(app.PublishPlayer, ...)`：改类属性，不受影响。
- `patch('UnipusAI_Helper.WebDriverWait')`（9 处）、`patch.object(m, 'WebDriverWait')`（7 处）：第 2 步没处理的那些，本步把测答题器、Publish、内容处理器的几条改到对应模块。
- `patch('UnipusAI_Helper.WebDriverHelper.safe_click')`、`patch.object(m.WebDriverHelper, ...)`：改类属性，不受影响。
- 主要涉及的测试文件：`tests/test_publish_quiz.py`（25 处 patch）、`tests/test_publish_transcript_fill.py`、`tests/test_task_safety.py`、`tests/test_redo_controls.py`、`tests/test_no_live_score_control.py`、`tests/test_rescore.py`。

**自检方法**：每改完一个测试文件，挑一两条关键测试，临时把被 patch 的函数改成直接抛异常，确认测试会失败（证明 patch 确实生效），然后恢复。

## 4. 本步完成标准

- 主模块只剩 `AISolver`、`start_application` 和转发导入，大约 6000 行。
- 第 1 步方案 2.5 节的全部验证通过。新版课程（Publish）相关的测试一项都不能少，因为它们最依赖 patch 路径。
- 交接文档列出新模块、iframe 深度状态的处理方式、改过 target 的 patch 清单，以及**留给第 4 步的 patch 清单**（`AISolver` 是调用方的那些）。
