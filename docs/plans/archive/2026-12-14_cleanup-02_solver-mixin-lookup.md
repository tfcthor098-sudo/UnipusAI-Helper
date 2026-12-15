# 整理 02：AISolver mixin 的跳转关系与测试桩

- **日期**：2026-12-14
- **基线**：`feat/fast-startup-and-study-features` @ `8e34084`
- **状态**：**A.1、A.3、B' 已完成**（2026-12-14），执行记录见 [交接 2026-12-14_05](../handoff/2026-12-14_05_solver-wiring-guard.md)。
  - A.2（IDE 类型提示）没做：这里无法打开 PyCharm 或 Pylance，验证不了跳转是否生效。按本文的规则，验证不了就先不改生产代码。
  - B 不排期。
  - 执行时的调整：
    - 护栏测试多加了一项：`AISolver` 与各 mixin 之间不能有同名属性（MRO 遮蔽）。
    - B' 没有用 `types.MethodType` 直接替换桩上的方法，而是保留 MagicMock，只设 `side_effect`。这样可以断言调用，单个测试也能改 `side_effect`；`test_task_safety` 里原本就有几处测试是这样覆盖 `_tab_failure_status` 的。
- **系列**：[01 巨型函数与超大文件](2026-12-14_cleanup-01_giant-functions.md) → 本文（02） → [03 换行符不统一](2026-12-14_cleanup-03_line-endings.md)
- **建议顺序**：03 → 02 → 01。本文要在 01 之前做，因为 01 拆出的方法怎么调用取决于本文。

---

## 1. 现状（事实）

**结构**

- `AISolver`（`solver/solver.py:45`）= 本体 + 9 个 mixin，共 164 个方法：本体 20、`TaskFlowMixin` 15、`PageFlowMixin` 20、`ReadingContextMixin` 18、`AnswerApiMixin` 18、`PublishFlowMixin` 41、`PublishQuizMixin` 8、`SsoRecoveryMixin` 10、`MediaMixin` 11、`SubmitWaitMixin` 3。
- 方法体里写死 `AISolver.xxx(self, ...)` 的共 **60 处**：`task_flow` 29、`page_flow` 10、`sso_recovery` 4、`publish_quiz` 3、`publish_flow` 2、`page_waits` 4、`publish/frame` 3、`publish/executor` 5。
- 这 8 个模块顶层各有一行 `AISolver = None` 占位，由 `solver/solver.py` 末尾（第 291 行起）的循环统一赋值。原因见 [2026-12-10_07 交接](../handoff/2026-12-10_07_split-04-aisolver-mixins.md)：它们不能在顶层 import `solver.py`（会循环导入）；也不能改成 `type(self).xxx`，因为测试里的 `self` 是 MagicMock。
- `reading_context`、`media`、`submit_wait`、`answer_api_mixin` **没有占位**。在这几个模块里写 `AISolver.xxx`，运行到那里会报 `NameError`。
- **没有测试检查占位是否都被赋值**（已 grep 确认）。新加了占位却忘了加进 `solver.py` 末尾的列表，运行时那里就是 `None`，要等真实运行到那条路径才会报错。

**测试桩**

- `tests/test_task_safety.py` 的 `solver_stub()` = `MagicMock(spec=AISolver)`，再给约 30 个方法设好返回值。它在 4 个测试文件里被调用了 42 次（`test_task_safety`、`test_homework`、`test_legacy_question_progress`、`test_writing_requirements`），测试用 `AISolver.方法(stub, ...)` 的写法调用约 71 处。
- 另有 9 个测试文件用 `object.__new__(AISolver)` 造真实实例。这种实例上 `self.xxx` 走真实实现，没有下面的问题。
- `solver_stub()` 里已经有两处「让桩执行真实实现」的先例：`_tab_failure_status`、`_wait_completed_task_redo_entry` 用 `side_effect = lambda: m.AISolver.xxx(solver)`。

**找方法**

- 方法在哪个文件，靠 `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」表（手工维护）或 `grep -n "def 方法名" unipus_helper/solver/*.py`。

## 2. 实际代价（2026-12-14 两次修复中遇到的）

- **MagicMock 会悄悄吞掉 `self.xxx` 调用**：`spec=AISolver` 只拦截不存在的名字。新方法只要定义在任何一个 mixin 里，桩上就有同名的 MagicMock，调用它会返回一个 MagicMock（真值为 True），真实逻辑不会执行。加 `_ensure_writing_length` 时，因为交接文档里写了这条约定，我才在 `page_flow` 里写成 `AISolver._ensure_writing_length(self, ...)`。（已在临时脚本里验证：桩上直接调用这个方法返回 `MagicMock`。）
- **生产代码要为测试桩绕弯**：`page_flow` 判断 `executor.last_text_write_failed` 时必须写 `is True`，`_ensure_writing_length` 里要加 `isinstance` 判断。原因是测试里的 `self.executor` 是 MagicMock，`getattr` 拿到的是真值。这两处判断对真实运行没有意义，只是为了让 MagicMock 不被误判。
- **调用关系看不出来**：`self.foo()` 的 `foo` 可能在 10 个文件中的任何一个。**推断**：IDE 的「跳转到定义」对 mixin 里的 `self` 推不出类型，基本用不上，只能靠查表或 grep。

## 3. 目标与边界

- 新写的代码可以放心用 `self.xxx(...)`，不需要记住「这个模块要写 `AISolver.xxx`」这种约定。
- 加占位却忘了登记时，单测要能直接报错，而不是等到真实运行。
- 不改变运行时行为，不改 mixin 的划分。

## 4. 方案

### A. 补护栏（小，建议马上做，1 个提交）

1. 新增 `tests/test_solver_wiring.py`：
   - import `unipus_helper.solver` 之后，遍历 `sys.modules` 里所有 `unipus_helper.*` 模块。凡是有 `AISolver` 这个模块属性的，必须 `is AISolver`，不能是 `None`。
   - 扫 `unipus_helper/**/*.py` 的源码：凡出现 `AISolver.` 的模块（`solver.py` 自身除外），导入后模块属性 `AISolver` 必须是这个类。这样「写了 `AISolver.xxx` 却没加占位」和「加了占位却没登记」都会在单测里失败。
2. 给 mixin 方法补上 IDE 能识别的类型（可选）：各 mixin 模块里加
   ```python
   from typing import TYPE_CHECKING
   if TYPE_CHECKING:
       from unipus_helper.solver.solver import AISolver as _SolverBase
   else:
       _SolverBase = object

   class PageFlowMixin(_SolverBase):
       ...
   ```
   运行时基类仍是 `object`，MRO 不变；只有类型检查器和 IDE 会把 `self` 当成 `AISolver`。这种写法要先在一个 mixin 上试，确认 PyCharm/VS Code（Pylance）里 `self.xxx` 能跳转再推广。**未验证**，可能需要改用 `Protocol`，试不通就放弃这一条。
3. 新增 `scripts/solver_method_map.py`：用 `ast` 打印「方法名 → 文件:行号」。`CODEBASE_GUIDE` 的表只保留按职责的说明，具体位置以脚本输出为准，避免手工表过时。

### B'. 桩里「默认执行真实实现」的名单（小到中，在 01 之前做）

把现有的两处先例推广成正式机制：

```python
REAL_METHODS = ('_tab_failure_status', '_wait_completed_task_redo_entry', '_ensure_writing_length', ...)

def solver_stub():
    solver = MagicMock(spec=m.AISolver)
    ...
    for name in REAL_METHODS:
        setattr(solver, name, types.MethodType(getattr(m.AISolver, name), solver))
    return solver
```

（已在临时脚本里验证：用 `types.MethodType` 重新绑定后，桩上调用 `_ensure_writing_length` 返回的是真实结果，不再是 `MagicMock`。）

- 纯逻辑、不碰浏览器的方法进名单：例如 `_ensure_writing_length`、01 里从 `_process_current_tab_content` 拆出的阶段方法。
- 进了名单的方法，生产代码里可以直接写 `self.xxx(...)`。
- 01 拆出来的代码原本就是内联的，在测试里本来就执行真实逻辑。把它们登记进名单后，测试行为和拆分前完全一致。
- 名单放在 `tests/test_task_safety.py` 的 `solver_stub()` 旁边，并在 `CODEBASE_GUIDE` 的说明里写一句「新加的纯逻辑方法要登记进 `REAL_METHODS`」。

### B. 彻底换掉 MagicMock 桩（大，不急）

`solver_stub()` 改成真实实例：`object.__new__(AISolver)`，再把会碰浏览器、AI、文件的方法逐个 `patch.object` 掉。之后 `self.xxx` 默认都走真实实现。这样就可以把 60 处 `AISolver.xxx(self, ...)` 机械替换成 `self.xxx(...)`，删掉 8 个占位和 `solver.py` 末尾的赋值循环，生产代码里为桩写的 `is True` / `isinstance` 也可以去掉。

代价：现有测试隐式依赖「没设返回值的方法都返回 MagicMock」。换成真实实例后，这些方法会开始执行真实代码，可能去碰 `driver`。所以要逐个测试查清楚它依赖了哪些「隐式 mock」，再显式 patch。涉及 4 个文件、42 处桩。**推断**：工作量至少是 A + B' 的 3~5 倍。等 A、B' 稳定后，有空再单独做。

### C. mixin 改为组合（不推荐）

把 mixin 变成独立对象（`self.page_flow = PageFlow(self)`），改动面会覆盖所有调用和全部 patch 目标，收益和 B 差不多，不做。

## 5. 推荐

先做 **A**（1 个提交），再做 **B'**（1 个提交，先只登记现有的两处和 `_ensure_writing_length`），然后才开始 01。**B** 不排期。

## 6. 验收标准

- A：`test_solver_wiring.py` 通过。手动验证护栏有效：临时把 `page_flow` 从 `solver.py` 末尾的列表里去掉，测试必须失败；验证完恢复。
- B'：`REAL_METHODS` 生效。抽查一个测试：把名单里的方法改坏（比如直接 `return None`），驱动它的测试必须失败；验证完恢复。
- 全量单测通过（基线 580 项）。
- `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」说明、`docs/handoff/README.md` 的「AISolver 名字注入」条目已同步更新。

## 7. 风险与注意

- A 和 B' 只改测试和文档，不碰生产代码，不需要重打 exe。如果做了 A.2（类型提示），只在 `TYPE_CHECKING` 下导入，运行时不受影响；改完仍要跑一次源码冒烟。
- 改 `solver_stub()` 会影响 4 个测试文件。如果 Gemini 或其他会话也在改这些测试，先协调好再动手。
