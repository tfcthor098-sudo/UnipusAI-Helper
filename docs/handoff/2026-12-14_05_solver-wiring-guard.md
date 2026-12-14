# 2026-12-14 AISolver mixin 接线护栏、方法位置脚本、测试桩真实方法名单（整理方案 02）

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `f06debe`
- **工作区状态**：A 已提交 `5b22986`；B' 与本记录随下一个提交。两次都推送到 fork。
- **记录人**：Claude

## 1. 背景与问题

方案见 [../plans/2026-12-14_cleanup-02_solver-mixin-lookup.md](../plans/2026-12-14_cleanup-02_solver-mixin-lookup.md)。

**接线全靠人记**

- mixin 方法体里写死的 `AISolver.xxx(self, ...)` 靠模块级 `AISolver = None` 占位加上 `solver/solver.py` 末尾的赋值循环才能用。
- 漏加占位会 `NameError`；加了占位却没登记会是 `None`。两种情况都只在真实运行到那条路径时才报错，原来没有任何测试检查。

**找方法靠手工表**

- 方法定义在哪个文件，只能查 `CODEBASE_GUIDE` 的手工表或 grep。

**测试桩会吞掉调用**

- 测试桩 `solver_stub()` 是 `MagicMock(spec=AISolver)`，会把 `self.xxx(...)` 接住、返回 MagicMock，真实逻辑不执行，测试照样能过。
- 所以写新代码时必须记得用 `AISolver.xxx(self, ...)` 调用。

## 2. 设计决策

- **护栏用 AST 判断**，不用文本搜索：只认 `AISolver.xxx` 这种属性访问，注释和字符串里提到的不算。`solver.py` 自己定义这个类，排除在外。
- **新增「不能有同名属性」检查**：`AISolver` 与 9 个 mixin 之间同名的方法或常量，按 MRO 只有排在前面的生效。现状是 0 个重名，164 个方法。
- **方法位置脚本只读源码**：不导入应用，秒出结果。用一项测试拿运行时的类核对它，防止脚本和代码脱节。
- **B' 的实现方式**：保留 MagicMock，只给名单里的方法设 `side_effect = functools.partial(AISolver.xxx, solver)`。
  - 好处：可以断言调用，单个测试也能改 `side_effect`。`test_task_safety` 里原本就有测试这样覆盖 `_tab_failure_status`，直接替换成真实方法会把它们弄坏。
  - 原来的两处 `lambda` 先例（`_tab_failure_status`、`_wait_completed_task_redo_entry`）并进名单，再加上 `_ensure_writing_length`。
- **生产代码一行没动**：`page_flow` 里的 `AISolver._ensure_writing_length(self, ...)`、为桩写的 `is True` / `isinstance` 判断都保持原样，以后改动这些地方时再顺手换成 `self.xxx`。因为生产代码没变，不需要重打 exe。
- **A.2（IDE 类型提示）没做**：在这里验证不了 PyCharm 或 Pylance 里的跳转。按方案的规则，验证不了就不为它改生产代码。

## 3. 改动清单与核心符号

**提交 `5b22986`（A）**

- `tests/test_solver_wiring.py`（新增 5 项）：
  - `SolverWiringTests.test_modules_calling_aisolver_by_name_see_the_class`
  - `test_no_loaded_module_keeps_a_none_placeholder`
  - `test_mixins_do_not_shadow_each_other`
  - `SolverMethodMapScriptTests.test_static_map_matches_runtime_classes`
  - `test_filter_prints_file_and_line`
- `scripts/solver_method_map.py`（新增）：
  - `method_map()` 返回 `(方法名, 路径:行号, 类名)`；
  - `main(argv)` 按名字片段过滤输出，没有匹配时退出码为 1。
- `docs/CODEBASE_GUIDE.md`：「AISolver 方法分布」改为用脚本查具体位置，并补充护栏说明。

**下一个提交（B' + 文档）**

- `tests/test_task_safety.py`：新增模块级 `REAL_METHODS`（`_tab_failure_status`、`_wait_completed_task_redo_entry`、`_ensure_writing_length`）。`solver_stub()` 统一给它们设 `side_effect`，删掉原来的两处 `lambda`。
- `tests/test_solver_wiring.py`：新增 `SolverStubRealMethodsTests` 4 项，分别验证：
  - 名单里都是 `AISolver` 的方法；
  - 经 `self` 调用时走真实实现，并且仍能断言调用；
  - 单个测试仍能把它改成假返回值；
  - 作为对照，没登记的方法仍被 MagicMock 接住。
- `docs/CODEBASE_GUIDE.md`：补充 `REAL_METHODS` 的用法。
- `docs/plans/2026-12-14_cleanup-02_solver-mixin-lookup.md`：更新状态和执行时的调整。

## 4. 验证与测试结果

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_solver_wiring.py" -v`：A 完成时 5 项通过，B' 完成后 9 项通过。
- **故意弄坏 A 的接线，确认护栏会报错**。这两个文件改之前没有未提交改动，验证完用 `git checkout` 还原，还原后重新通过：
  - 把 `_page_flow` 从 `solver.py` 末尾的赋值列表去掉：两项接线测试都失败，并指出 `unipus_helper.solver.page_flow`。
  - 在 `MediaMixin` 里加一个 `_vocab`（它本来属于 `ReadingContextMixin`）：同名检查失败，报 `{'_vocab': ['ReadingContextMixin', 'MediaMixin']}`。
- **故意弄坏 B' 的名单，确认它在起作用**：从 `REAL_METHODS` 去掉 `_tab_failure_status` 后，新测试失败，`test_task_safety.py` 原有的一项测试也失败。还原后两者都通过。
- `scripts/solver_method_map.py` 手动运行：
  - 全量输出 164 行，与运行时方法数一致；
  - `writing tab_failure` 输出 `reading_context.py:606` 和 `solver.py:150`；
  - 没有匹配时退出码为 1。
- 全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER`）：A 完成时 587 项通过，B' 完成后 591 项通过（原 582 项，新增 9 项）。
- **未运行**：
  - 重打 exe：生产代码没有改动，包里内容不变。
  - 真实账号实测：同上。

## 5. 后续注意事项与待办

- **整理方案 01（拆 `_process_current_tab_content`）可以开始了**：拆出来的纯逻辑方法登记进 `REAL_METHODS`，再用 `self.xxx(...)` 调用，测试行为和拆分前一致。
- **新增 `AISolver` 方法时**：
  - 优先写 `self.xxx(...)`，纯逻辑方法顺手登记进 `REAL_METHODS`；
  - 确实需要写 `AISolver.xxx` 的，`test_solver_wiring` 会提醒你加占位并登记。
- **方案 B 不排期**：把桩换成真实实例，去掉 60 处 `AISolver.xxx` 和全部占位。
