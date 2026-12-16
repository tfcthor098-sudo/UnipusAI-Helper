# 2026-12-16 面向 iCorrect 评分机制的写作题提示词与默认字数优化

- **日期**：2026-12-16
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `48c9032`（原实现于 `1636a4e`，提交前与 `48c9032` 无冲突）
- **工作区状态**：已提交（待用户真机实测）
- **记录人**：Gemini（经用户明确授权直接实施）

## 1. 背景与问题

用户实测 Unit 2 / Unit 3 `Career skills / Writing task` 重做后分别得 70 分与 76/78 分，并提供了 Unit 2（70 分，173 词）在 U 校园 iCorrect「作答详情」中的四维星级与教师评语：

- **四维星级**：内容 **3.0 星**（最低），语言 / 篇章结构 / 技术规范各 **3.5 星**；
- **机器评语**：`词汇积累不足，建议增加词汇积累，提升词汇量`、`部分句子不通顺，整体语义表达受到影响`、`存在少量单词拼写错误`、`出现少数语法错误`。

逐条对照日志中实际提交的 173 词正文（`ucampus_2026-12-16_14-43-06.log:784-797`）定位到 4 个短板：
1. **默认字数偏短且客套话偏多**：`DEFAULT_WRITING_WORDS = (150, 200)` 下 173 词去掉称呼/落款/联系方式后纯正文仅约 145 词，且结尾两段 52 词重复写联系客套话，内容展开不足。
2. **词汇与句式偏保守基础**：原提示词强调「直截了当、不要硬塞生僻词」，模型偏向初高中高频词且 `meeting` / `Star Garment Co. Ltd.` / `December` 等实词反复重复，触发 iCorrect「词汇积累不足」。
3. **编造占位邮箱触发拼写误判**：原提示词仅禁止编造人名和公司名，扩写提示词甚至主动提示补充「联系方式」，导致模型编造 `sales@stargarment.com` 与 `+86 21 1234 5678`，拼合域名 `stargarment` 易被词典判拼写错误。
4. **语域/搭配冲突与段间衔接偏弱**：商务信函混用外交词 `bilateral meeting`，同句混用纸质信 `enclosed` 与邮件 `attached`，段落篇幅不均（44/66/39/13 词）。

## 2. 根因与设计决策

- **提高默认字数目标（不影响显式字数与 `short/brief` 题）**：`writing_rules.py` 将 `DEFAULT_WRITING_WORDS` 从 `(150, 200)` 提升至 `(200, 250)`，让无显式字数的写作题在写入前即保证 200+ 词（纯正文 ~180–220 词）；题目写明字数或带 `short/brief` 时原规则不变。
- **针对 iCorrect 四维升级写作提示词**：
  - 内容：要求实质内容占 80% 以上，充分展开背景原因、影响、细节与后续安排，禁止重复客套话凑字数；
  - 结构：要求各段篇幅均衡，善用自然正式衔接表达（`Furthermore` / `In addition` / `Prior to` / `Consequently` 等）；
  - 语言与句式：主动选用 CET-6 及以上准确进阶/商务词汇，自然同义替换高频实词，交替使用从句、非谓语及正式条件倒装（如 `Should you require...`），同时显式规避 `bilateral` 语域错位与 `enclose`/`attach` 混用；
  - 规范与拼写：严禁编造材料未给出的人名、公司名、邮箱、网址或电话号码，输出前逐词核对拼写、大小写、标点及美/英拼写统一。
- **同步修正扩写提示词**：`reading_context.py` `_ensure_writing_length` 去掉诱导补充「联系方式」的表述，改为重点扩充实质细节、同步提升高阶词汇与句式多样性、严禁编造邮箱/网址/电话。

## 3. 改动清单与核心符号

- `unipus_helper/writing_rules.py`：`DEFAULT_WRITING_WORDS` 调整为 `(200, 250)`。
- `unipus_helper/prompt_builder.py`：`PromptBuilder._WRITING_GENRE_HINTS` 与 `PromptBuilder._writing_instructions`（四维定向优化，保留无「简洁」字样约定及既有体裁模板语义）。
- `unipus_helper/solver/reading_context.py`：`ReadingContextMixin._ensure_writing_length` 扩写指令同步收紧防编造邮箱/电话与提质要求。
- `tests/test_writing_requirements.py`：更新默认词数区间断言，补充 CET-6 词汇/句式多样/禁编造邮箱电话/实质内容占比断言，新增 `test_173_word_default_writing_triggers_expansion_to_200_plus` 回归用例。

## 4. 验证与测试结果

- **定向单测**：
  - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_writing_requirements.py" -v` → **24 项通过**（原 23 + 新增 1）；
  - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_code_size_budget.py" -v` → **14 项通过**；
  - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_solver_wiring.py" -v` → **9 项通过**。
- **全量单测（含无头 Chrome）**：设 `UNIPUS_TEST_CHROMEDRIVER=D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe` 运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **849 项全部通过（OK，耗时 139.5s）**。
- **代码体量与换行符**：`.venv\Scripts\python.exe scripts\size_report.py` 全部在预算内；4 个改动文件均为纯 LF（`CRLF: 0`）。
- **重新打包与自检**：备份 `config.json` 与 `logs` 到 `logs\dist-backup\20261216_writing_icorrect\`，使用 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重新打包成功，恢复配置与日志并验证 `config.json` SHA256 一致，离线 `--smoke-test` 返回 `SMOKE_EXIT=0`（`frozen=true`、`qml_files=["Main.qml", "ConfigEditor.qml"]`、`low_score_redo=true` 等全部通过）。
- **未运行项**：真实账号登录 U 校园重跑写作题实测得分变化（待用户使用新版打包程序实测观察 200–250 词与四维星级变化）。

## 5. 后续注意事项与待办

- 实测写作题时可关注日志中的「写作题字数 N 词（要求不少于 200 词）」以及正文是否不再出现编造的邮箱/电话与高频实词反复重复，并对比 iCorrect 四维星级与总分变化。
- 若后续实测发现某类应用文因 200–250 词在学习节奏（180 字/分）下逐字打字耗时偏长，且输入框仍发生「逐字输入后回读为空 → JS 同步兜底」，可单独评估对受控长文本输入框提前检测并切换 JS 同步的优化方案。
