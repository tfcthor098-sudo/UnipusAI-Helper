# 拆分 UnipusAI_Helper.py（第 4/4 步）：把 AISolver 按职责拆成 mixin

- **日期**：2026-12-10
- **前置条件**：[第 3 步](2026-12-10_split-03_answer-executor-and-handlers.md) 已完成并提交（主模块只剩 `AISolver`、`start_application` 和转发导入）
- **系列**：[第 1 步](2026-12-10_split-01_runtime-and-login.md) → [第 2 步](2026-12-10_split-02_parsing-prompt-ai.md) → [第 3 步](2026-12-10_split-03_answer-executor-and-handlers.md) → 第 4 步（本文）

> **开工前先读第 1 步方案的第 2 节「通用规则」**，本文不重复。

---

## 1. 本步范围与思路

`AISolver` 写方案时在第 10871~16370 行，约 5500 行、180 多个方法，是任务流程的总控。不改变任何方法的行为，把方法按职责分到多个 **mixin 类**，`AISolver` 继承它们：

```python
# unipus_helper/solver/solver.py
class AISolver(TaskFlowMixin, PageFlowMixin, ReadingContextMixin, AnswerApiMixin,
               PublishFlowMixin, PublishQuizMixin, SsoRecoveryMixin, MediaMixin, SubmitWaitMixin):
    def __init__(...): ...   # 原样保留
```

选择 mixin 的原因：
- 方法仍然挂在 `AISolver` 上，`self.xxx()` 互相调用不用改。测试里的 `object.__new__(AISolver)`、`patch.object(AISolver, '方法名')`、`AISolver.SSO_PAGE_RELOAD_ATTEMPTS` 都能继续用（`patch.object` 设置在 `AISolver` 上，按 MRO 查找时优先命中）。
- 写方案时已确认：`AISolver` 内**没有** `self.__xxx` 双下划线属性（拆到 mixin 后名称改编会变）；**没有** `super()` 调用；**有** 25 个类属性常量，跟着使用它们的 mixin 走。

## 2. 分组清单（写方案时的行号，动手前按方法名重新定位）

| 新模块 / mixin | 方法范围（起始方法 ~ 结束方法） | 约行数 |
| --- | --- | --- |
| `solver/solver.py` → `AISolver` 本体 | `__init__`（10873）~ `_record_unconfirmed_publish_question`（11087）：初始化、停止、窗口检查、进度跟踪 | 220 |
| `solver/task_flow.py` → `TaskFlowMixin` | `process_selected_tabs`（11095）~ `_process_selected_tab`（11823~11953）：批量处理、读分、低分重做、点击目录任务 | 860 |
| `solver/reading_context.py` → `ReadingContextMixin` | `_answer_chunked_fill`（11954）~ `_repair_questions`（12492~12529）：阅读材料、词汇、口语稿 | 580 |
| `solver/page_flow.py` → `PageFlowMixin` | `_is_skipped_record_only_page`（12530）~ `_keyword_positions`（12705~12752）；`_process_current_tab_content`（13094~13670）；`_extract_single_answer`（15531）~ `_page_needs_answer`（15853~15871）：当前页处理、内容哈希、Tab、确认弹窗 | 1150 |
| `solver/answer_api_mixin.py` → `AnswerApiMixin` | `_answer_api_provider`（12753）~ `_answer_api_report`（13084~13093） | 340 |
| `solver/publish_flow.py` → `PublishFlowMixin` | `_is_publish_page`（13671）~ `_normalize_dropdown_placeholder`（13916 之前）；`_publish_prepare_scope`（14559）~ `_publish_find_next_button`（15507~15530） | 1220 |
| `solver/publish_quiz.py` → `PublishQuizMixin` | `_normalize_dropdown_placeholder`（13916）~ `_publish_process_quiz`（14115~14270） | 355 |
| `solver/sso_recovery.py` → `SsoRecoveryMixin` | `SSO_LOGIN_HOSTS` 等常量（约 14271 起，JS 第 1 步已挪到 `sso_scripts`）~ `_run_sso_autofill`（14534~14558） | 290 |
| `solver/media.py` → `MediaMixin` | `_release_transcriber`（15872）~ `_has_video_on_page`（16211~16220）：转写、截图、音视频预处理 | 350 |
| `solver/submit_wait.py` → `SubmitWaitMixin` | `_wait_for_submit_complete`（16221）~ `_wait_for_content_change`（16348~16370） | 150 |
| `solver/__init__.py` | `from .solver import AISolver` | — |

分组只是建议。某个方法明显属于另一组时可以调整，但要在交接文档里说明。mixin 之间互相调用 `self.xxx()` 没有问题，**不要为了「解耦」改调用方式**。

## 3. 必须处理的细节

1. **方法体内写死的 `AISolver.xxx`（写方案时共 40 处）**：例如 `AISolver._is_fatal_driver_error(exc)`、`AISolver._is_sso_login_url(url)`。挪到 mixin 模块后，这个名字在那里没有定义，而且 mixin 模块不能 import `solver.py`（会循环）。统一改为：
   - 实例方法里改成 `type(self).xxx`（比写 mixin 类名好：测试 `patch.object(AISolver, 'xxx')` 时仍能命中被 patch 的版本）；
   - `classmethod` 里改成 `cls.xxx`；
   - `staticmethod` 里如果引用了 `AISolver.`，改成它所在 mixin 的类名，或者把它改成 `classmethod`。改 `staticmethod` 前先确认没有外部代码以 `AISolver.xxx(...)` 的形式调用它（外部调用不受影响，因为仍然能通过继承访问到）。
   - 这是本系列唯一允许的「代码改写」，只能是机械替换，每一处都要记进交接文档。
2. **类属性常量**：跟着使用它们的 mixin 走。被多个 mixin 共用的常量放进 `AISolver` 本体（mixin 通过 `self.` 访问，运行时能拿到），或者放进 `solver/constants.py`。
3. **`UCampusBot` 的注入点改回直接导入**：第 1 步给 `UCampusBot.solver_cls` 做了注入。本步改为在 `unipus_helper/ucampus_bot.py` 里直接 `from unipus_helper.solver import AISolver`，删掉注入。`AISolver` 内有 1 处引用 `UCampusBot`，先 grep 确认它的用途；如果会造成循环导入，就改成在函数内部延迟导入 `unipus_helper.ucampus_bot`（这是子模块之间的导入，不是导入主模块，所以允许）。
4. **主模块收尾**：`UnipusAI_Helper.py` 只保留：`_prepare_frozen_stdio` 的调用时机（若第 1 步保留在这里）、全部转发导入（保证 `UnipusAI_Helper.X` 和 `globals()` 注入继续可用）、`UCampusBot.app_globals = globals()`、`start_application`、`if __name__ == '__main__'`。目标是 300 行以内。
5. **第 2、3 步留下的 patch**：上一步交接文档里「留给第 4 步」的清单，以及目前仍指向主模块的「替换名字」类 patch，例如：
   - `patch.object(app, '_wait_for_unit_container')`（2 处）、`patch.object(m, 'select_course_unit')`（5 处）、`patch.object(app, 'select_course_unit')`；
   - `patch('UnipusAI_Helper.WebDriverWait')`、`patch.object(m, 'WebDriverWait')`、`patch('UnipusAI_Helper.PublishFrameContext')` 中测 `AISolver` 的那些。

   **target 改成调用方方法所在的 mixin 模块**（例如 `unipus_helper.solver.task_flow.select_course_unit`）。一条测试经过多个 mixin 时，每个调用方模块都要 patch。改完后按第 3 步方案第 3 节的「自检方法」抽查。
6. **主要涉及的测试文件**：`tests/test_sso_relogin.py`、`tests/test_task_safety.py`、`tests/test_browser_session_loss.py`、`tests/test_redo_controls.py`、`tests/test_rescore.py`、`tests/test_publish_quiz.py`、`tests/test_homework.py`、`tests/test_study_pacing.py`。

## 4. 本步完成标准与收尾

- `AISolver` 拆成 10 个左右、每个不超过约 1200 行的文件；`UnipusAI_Helper.py` 不超过约 300 行。
- 第 1 步方案 2.5 节的全部验证通过，测试数不少于上一步。另外用 exe 的 `--smoke-test` 和源码直跑（`python UnipusAI_Helper.py`，确认只加载了一份主模块：GUI 能收到日志）各验证一次。
- **整个系列的收尾**：
  - 重写 `docs/CODEBASE_GUIDE.md` 的模块地图，写清每个功能在哪个文件、哪个类或 mixin，方便以后直接定位；
  - 在 `docs/handoff/README.md` 的状态快照里注明拆分已完成，以及新的「先看哪个文件」入口；
  - 提醒用户：`headless_*.py` 等本地调试脚本依赖 `UnipusAI_Helper.X` 转发导入，应该仍然可用，但没有测试覆盖，请用户自己跑一下常用的那几个。
