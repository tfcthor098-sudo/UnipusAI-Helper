# 2026-12-15 AI 上下文隔离收进 `ai_client`（整理方案 05 第 3 项）

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `189a03c`
- **工作区状态**：代码、测试与文档在同一个提交里，推送到 fork。`GEMINI.md`、`docs/handoff/README.md` 中归档链接那一处，以及 `docs/plans/` 的归档移动，是别人的未提交改动，未动、未提交。
- **记录人**：Claude（方案：[../plans/2026-12-14_05_context-saving-cleanup.md](../plans/2026-12-14_05_context-saving-cleanup.md) 第一节）

## 1. 背景与问题

多题组页面逐块作答（`PageFlowMixin._answer_question_block`）要临时隔离 AI 上下文：只给本块文章、清空对话历史，结束后恢复外层。原来这段逻辑直接写在 `page_flow.py` 里，读写 `OpenAICompatibleClient` 的三个字段（`material_messages`、`accumulated_passages`、`conversation_history`），有两处隐式耦合：

- 恢复时按内容前缀 `'【阅读材料'` 区分阅读材料和音视频转写，这个前缀在 `ai_client._add_context_if_new` 里定义，两边靠字符串约定；
- `material_messages` 只能原地修改：`solver/media.py`（`_processed_audio_context`）和 `solver/reading_context.py`（`_loaded_reading_context`）用 `is` 判断上下文是否换过。这条约束只写在 `_answer_question_block` 的注释里。

## 2. 设计决策

- 隔离逻辑整段搬进 `OpenAICompatibleClient.isolated_context(passage="", *, inject=True)`（`contextmanager`），语义与原来逐条一致：
  - 进入：对话历史清空；`passage` 非空时原地清空材料和材料哈希，`inject=True` 才注入这篇文章；`passage` 为空时保留外层材料；
  - 退出（`finally`，含异常、提前 `return`）：恢复外层材料、哈希、历史；块内新增的非阅读材料（音视频转写）消息和哈希保留，阅读材料消息去掉，本块文章的哈希去掉。
- 只把 `getattr(ai_client, ..., None)` 这类防御写法换成直接读自己的字段（在类里一定存在），其余判断原样保留。
- 「是否注入」仍由调用方算（`_passage_embedded` 看的是题目，属于页面流程），作为 `inject` 传入。
- 阅读材料标签提成模块常量 `READING_LABEL`，`_add_context_if_new` 和 `isolated_context` 共用；材料哈希提成 `_context_hash`。
- 「只能原地修改」的约束和依赖它的两处写进 `OpenAICompatibleClient` 的类说明。

## 3. 改动清单与核心符号

- `unipus_helper/ai_client.py`：新增 `READING_LABEL`、`_context_hash`、`OpenAICompatibleClient.isolated_context`，类说明写明原地修改约束；`add_passage_if_new` / `_add_context_if_new` 改用 `READING_LABEL` 与 `_context_hash`（行为不变）。
- `unipus_helper/solver/page_flow.py`：`_answer_question_block` 从约 48 行缩成 13 行，改为 `with self.ai_client.isolated_context(block_passage, inject=not _passage_embedded(...))`；学习节奏等待（`_wait_for_reading_passage`）仍在进入隔离之前。
- `tests/test_ai_client_context.py`（新增 9 项）：用真实 `OpenAICompatibleClient`（空配置，`enabled=False`）覆盖：有文章时只剩本篇且历史为空、`inject=False` 时材料为空、无文章时保留外层、块内历史不外泄（含换新列表）、块内新增转写保留而阅读材料不保留（有/无文章两种）、异常与提前返回都能恢复、`READING_LABEL` 与消息前缀一致；每项都 `assertIs` 列表对象不变。
- `tests/test_multiblock_homework.py`：`FakeAI` 改为继承 `OpenAICompatibleClient`，只覆盖 `__init__`（空配置）和 `ask`，删掉自带的 `add_passage_if_new`，走真实实现。
- `docs/CODEBASE_GUIDE.md`：「常见坑」该条改成「用 `ai_client.isolated_context`」；多题组页面说明与模块表同步。

## 4. 验证与测试结果

- 新测试单跑：`-p "test_ai_client_context.py"` 9 项通过；`-p "test_multiblock_homework.py"` 22 项通过（未设驱动时跳过 9 项无头 Chrome）。
- 反证：把 `isolated_context` 里的 `materials[:] = []` 改成 `self.material_messages = materials = []`，新测试 6 项失败（都是 `assertIs` / 恢复断言），改回后通过。
- 全量：设 `UNIPUS_TEST_CHROMEDRIVER` 后 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，739 项全部通过（原 730 项 + 新增 9 项）。
- 重打 exe：备份发布目录的 `config.json` 和 `logs\` 到 `logs\dist-backup\20261215_103623\` 后运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`，结果见下方「打包」。
- **未运行**：真实账号实测。只改结构、行为不变，下次跑多题组作业（如 `阅读5-Book 1`）时顺便确认 AI 每块只拿到本块文章即可。

## 5. 后续注意事项与待办

- 以后要临时隔离上下文（例如别的整卷页面），直接用 `isolated_context`，不要再自己保存/恢复三个字段。
- 原有行为里有一处值得留意（本次保持不变）：块内如果又通过 `add_passage_if_new` 加了**别的**阅读材料，退出时消息被去掉，但哈希会留在 `accumulated_passages` 里，之后同一篇材料会被当成「已存在」跳过。目前块级 `scoped_material=True` 不会补抓整页材料、需要切 Learning 页时直接停止，所以正常流程碰不到；以后如果放开块内加载材料，要一起改这里。
- 方案 05 下一步是第 4 项「拆分 `page_flow.py`」，要搬的多题组方法里已包含本次改过的 `_answer_question_block`。
