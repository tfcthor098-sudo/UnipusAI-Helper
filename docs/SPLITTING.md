# 代码拆分手册

代码会一直变大。这份手册规定：**什么时候拆**由体量预算测试触发，**拆不拆**由用户决定，**怎么拆**按下面的固定流程。Claude 和 Gemini 都按这份手册来；超预算时的总规则写在 [../AGENTS.md](../AGENTS.md)「代码体量与拆分」。

## 一、触发：体量预算

- 预算表：[`scripts/size_budget.json`](../scripts/size_budget.json)。护栏测试：`tests/test_code_size_budget.py`，全量单测时自动跑。
- 范围：`UnipusAI_Helper.py`、`unipus_helper/`、`scripts/` 下的 `.py`。`tests/` 和根目录本地调试脚本（`headless_*.py` 等）不管。
- 默认上限：**文件 1000 行，函数 150 行**（物理行数，函数从 `def` 行算到最后一行，嵌套函数单独算一次）。
- 已经超标的文件 / 函数登记在预算表里，各有自己的 `limit`，必须写 `reason`。登记或调高时，`limit` 取当时行数加余量：**文件 +100，函数 +30**。
- **上限只收不放**：实际行数比 `limit` 少出 200 行（函数 60 行）以上，要把 `limit` 调低；回到默认上限以内，删掉这条。
- 函数的键写成 `路径::类名.方法名`，嵌套函数是 `外层.内层`，例如 `unipus_helper/solver/task_flow.py::TaskFlowMixin.process_selected_tabs`。

看现状和挑拆分对象：

```
.venv\Scripts\python.exe scripts\size_report.py            # 预算核对 + 拆分候选 + 100 行以上的函数
.venv\Scripts\python.exe scripts\size_report.py --days 14  # 换统计窗口
.venv\Scripts\python.exe scripts\size_report.py --check    # 只核对，有问题返回 1
```

拆分候选按「行数 × 近 N 天修改次数」排序。**行数大不等于痛点**：经常改的大文件才值得拆；很少动的大文件，调高预算并写明原因也是正常选择。

## 二、超预算时怎么办

1. 当次业务改动照常做完，**不在同一个提交里拆分**。
2. 在同一个提交里登记或调高预算，`reason` 写明是哪次改动、为什么这次不拆（例如「2026-12-20 加听力重做入口 +60 行，暂不拆，见交付说明」）。
3. 交付时告诉用户哪个文件 / 函数超预算、现在多少行、`size_report` 里近期修改次数是多少，由用户决定拆不拆。
4. 要拆：先在 `docs/plans/` 写拆分方案（分段地图、搬到哪、风险和反证），按 GEMINI.md 的分工，Gemini 出方案、Claude 实施；方案确认后按下面的流程做，**每步单独提交**。

## 三、拆分原则

- **先稳边界再拆内部**：文件级纯搬家 → 补自动化护栏 → 函数 / 状态重构 → 收拢隐式耦合。重构和业务行为改动绝不放在同一个提交里；拆的过程中发现的 bug 另记下来，不顺手修。
- **需求驱动**：只拆已经造成阅读或修改困难的热点。衡量标准是改一处逻辑时只需读一个约 300 行的范围，不追求凑行数。
- **零破坏**：主模块转发导入、包 `__init__.py` 重导出、mixin 保持类接口不变，所有已有入口、测试和本地调试脚本照常可用。
- **隐式约定变护栏**：拆分时新出现的结构规则（接线、导出、顺序、对象身份等）要配单元测试，并用「故意改坏看测试是否报错」做反证。
- **文档同步**：`docs/CODEBASE_GUIDE.md`、`scripts/solver_method_map.py`、`docs/handoff/` 跟着改，让新对话能直接定位到几百行的目标文件。

## 四、文件级拆分（纯搬家）

1. **动手前**：`git status` / `git diff --stat`。要拆的文件里有别人未提交的改动时，先问用户，不要连同别人的改动一起搬。
2. **分段地图**：按职责把方法分类，列出每类的方法名、行号、行数，决定每类去哪个新模块（参照 [plans/2026-12-14_05_context-saving-cleanup.md](plans/2026-12-14_05_context-saving-cleanup.md) 第二节）。
3. **记录基线**：用 `inspect.getsource` 记录要搬的每个方法 / 函数的源码，以及类的成员集合（如 `AISolver` 上全部成员）。
4. **原样切出**：用脚本按 AST 行号切出方法源码（含装饰器），方法体一个字不改；新模块的 import 从原模块已有的 import 里按实际用到的名字挑。多个模块共用的状态类、常量放进独立小模块（如 `solver/tab_run.py`），避免循环导入。
5. **接线**（按被拆的对象选）：
   - `AISolver` mixin（`unipus_helper/solver/`）：新 mixin 加进 `solver.py` 里 `AISolver` 的基类列表；方法体里写了 `AISolver.xxx` 的模块要有 `AISolver = None` 占位，并登记进 `solver.py` 末尾的赋值列表。
   - `AnswerExecutor` mixin（`unipus_helper/executor/`）：`AnswerExecutor` 本体和 `execute` 留在 `answer_executor.py`，对外导入路径不变。
   - 解析策略（`unipus_helper/parser_strategies/`）：在 `__init__.py` 里重导出并加进 `__all__`。
   - 从根模块搬出的名字：`UnipusAI_Helper.py` 保留转发导入，`from UnipusAI_Helper import X` 继续可用。
6. **patch 目标**：grep 测试里打在原模块上的 patch（`patch('unipus_helper.xxx.Y')`、`patch.object(module, ...)`、`module.time.sleep` 之类）。方法搬到哪个模块，patch 就改到哪个模块。
7. **测试桩**：`solver_stub()` 是 `MagicMock(spec=AISolver)`；静态方法不能登记进 `REAL_METHODS`，纯逻辑辅助函数写成模块级函数。
8. **验证**：
   - 搬完再用 `inspect.getsource` 逐个比对，只允许 import 不同；类成员集合前后一致；`git diff --color-moved=zebra` 看只是移动。
   - 全量单测全部通过，数量不变（命令见 CODEBASE_GUIDE「调试与验证建议」，要设 `UNIPUS_TEST_CHROMEDRIVER`）。
   - 反证：例如从 `solver.py` 末尾的赋值列表去掉新模块，`test_solver_wiring` 应当失败；改回后通过。
   - `python scripts/solver_method_map.py <名字片段>` 能查到方法的新位置。
   - `python scripts/size_report.py --check`：拆小的文件在预算表里调低上限或删掉那一条（测试会提醒）。
9. **文档**：更新 CODEBASE_GUIDE 的「目录与模块」、对应的「方法分布」表和「先看哪个文件」；在 `docs/handoff/` 写工作记录并更新 README 快照与索引。
10. **交付**：改了打包进 exe 的代码就重打 exe；真实账号实测写进交接记录的「未运行」项；单独提交，推送到 `fork`。

## 五、函数级拆分

- 先确认覆盖：要搬动、又没被测试覆盖的分支（尤其是提前 `return` 的路径）先补最少的测试，单独提交。
- 局部变量和闭包多的大函数，先引入状态对象（参照 `solver/tab_run.py` 的 `_TabRun`），只改成字段访问、不抽方法，单独提交；再从最独立的块开始抽，每抽一块一个提交。抽出的阶段方法返回小结果值，代替散落的 `return` / `continue` / `break`。
- **测试桩陷阱**：测试用 `solver_stub()` 作 `self` 时，拆出来的 `self.xxx()` 会被 MagicMock 吞掉、真实逻辑不执行，测试照样通过却悄悄失去覆盖。要么登记进 `REAL_METHODS`（不能是静态方法），要么写成 `AISolver.xxx(self, ...)`。
- 顺序敏感的长串判断改成步骤表（参照 `QuestionParser._find_containers` 的 `CONTAINER_STEPS`），并做反证：调换表里两步的顺序，应当有用例失败；没有就先补测试。

## 六、已有结构护栏

| 测试 | 管什么 |
| --- | --- |
| `tests/test_code_size_budget.py` | 文件 / 函数体量预算 |
| `tests/test_solver_wiring.py` | `AISolver` mixin 接线、`AISolver` 占位、同名遮蔽、`REAL_METHODS`、`solver_method_map.py` 与运行时一致 |
| `tests/test_executor_mixins.py` | `AnswerExecutor` mixin 接线 |
| `tests/test_parser_strategies_package.py` | 解析策略包的导出 |
| `tests/test_find_containers_steps.py` | 题目容器查找步骤表的顺序 |
| `tests/test_ai_client_context.py` | `material_messages` 只能原地修改等上下文约束 |

## 七、历次拆分记录

- 根模块拆成包（2026-12-10，四步）：[第 1 步](handoff/2026-12-10_04_split-01-runtime-and-login.md)、[第 2 步](handoff/2026-12-10_05_split-02-parsing-prompt-ai.md)、[第 3 步](handoff/2026-12-10_06_split-03-answer-executor-and-handlers.md)、[第 4 步 AISolver mixin](handoff/2026-12-10_07_split-04-aisolver-mixins.md)
- 函数级拆分：[`_process_current_tab_content`](handoff/2026-12-14_06_split-process-current-tab-content.md)、[`_find_containers` 步骤表](handoff/2026-12-15_03_find-containers-steps.md)
- 包内二次拆分：[`answer_executor`](handoff/2026-12-14_07_split-answer-executor.md)、[`parser_strategies`](handoff/2026-12-14_08_split-parser-strategies.md)、[`page_flow`](handoff/2026-12-15_02_split-page-flow.md)
