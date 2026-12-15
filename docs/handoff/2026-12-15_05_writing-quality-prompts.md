# 2026-12-15 内置写作题质量提示词（文体结构、通顺度、去模板化与可选词汇）

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `4c9be47`
- **工作区状态**：已提交；exe 已重打并通过离线自检
- **记录人**：Gemini

## 1. 背景与问题

用户改用 DeepSeek 新模型（`deepseek-v4.1-flash-1214-direct`）后，询问是否内置写作提示词以减少模板化表达；同时反馈上一轮写作题虽从 46 分升至 72 分，但平台评语指出「部分语句不通顺」。经检查：

- `PromptBuilder._writing_instructions` 目前只约束了字数、覆盖要点和纯文本去 Markdown，缺少文体结构、语法通顺度自查与去 AI 套话约束。
- `_ensure_writing_length` 扩写提示词未要求整篇重写衔接，模型容易机械拼接补词导致语句生硬。
- `PromptBuilder._vocabulary_block` 对带中文标签（如 `【题目要求】`）的写作题触发了与填空题相同的「用词必须取自表里的英文写法」硬要求，容易诱发强行塞词导致语句不通顺；而纯英文写作题又完全拿不到本单元参考词。

## 2. 根因与设计决策

- **文体细粒度识别**：在 `writing_rules.py` 将 `_WRITING_GENRES` 细分为 `practical`（通知/邮件/信函/备忘录/报告/提案等应用文）、`essay`（议论文/作文/文章/演讲等）、`narrative`（评论/博客/记叙/描述等）和 `general`（仅标字数的通用写作），新增 `detect_writing_genre(text, instructions)` 并写入 `WritingRequirement.genre`（带默认值 `"general"` 保持向后兼容）。识别优先看题目指示和 `write/draft/compose ... <文体>` 短语，防止阅读材料正文中偶然出现的 `letter`/`story` 干扰体裁判断。
- **质量提示词内置**：`PromptBuilder._writing_instructions` 新增 `_WRITING_GENRE_HINTS` 按体裁给出分段与语域要求，并加入两条精炼质量约束：①「语言地道通顺」明确主谓一致、时态统一、冠词介词搭配，禁止中式直译/逗号拼接/过长从句套娃，并要求输出前通读改顺；②「去模板化与用词」点名规避高频 AI 套话与机械过渡词，倡导自然同义替换而不硬塞生僻词。注意全篇避免出现「简洁」字样，不与既有单测及字数目标冲突。
- **扩写防拼接**：`ReadingContextMixin._ensure_writing_length` 在扩写指令里追加「整篇自然重写衔接，不要生硬拼接句子，保证语法准确、时态一致、读起来自然地道，避免套话堆砌」。
- **写作页词汇表改为温和参考**：`PromptBuilder._vocabulary_block` 接收 `directions`，将写作题与其他题分离——页面存在非写作且需词表的题目时保留原严格规则；纯写作页（无论题干含不含中文）且 `vocab_store` 非空时改为输出「本单元参考词汇（仅供自然选用）」，明确「仅自然贴合时融入 2-4 个，不要为了塞词牺牲句子通顺度」。

## 3. 改动清单与核心符号

- `unipus_helper/writing_rules.py`：细分 `_PRACTICAL_GENRES` / `_ESSAY_GENRES` / `_NARRATIVE_GENRES`，`WritingRequirement` 新增 `genre: str = "general"`，新增 `_classify_genre_token`、`detect_writing_genre`，`writing_requirement` 填充 `genre`。
- `unipus_helper/prompt_builder.py`：`PromptBuilder` 新增 `_WRITING_GENRE_HINTS`，升级 `_writing_instructions`（按文体结构 + 通顺度自查 + 去模板化与用词）；`_vocabulary_block(questions, directions="")` 为纯写作页改为可选参考词汇提示（最多 20 条），非写作题保持原严格约束。
- `unipus_helper/solver/reading_context.py`：`_ensure_writing_length` 扩写提示词追加整篇自然重写衔接与通顺度约束。
- `tests/test_writing_requirements.py`：新增 3 项并扩展既有断言，覆盖 4 类文体识别与正文干扰词隔离、分文体提示词与质量规则、写作页温和词表 vs 填空页严格词表、扩写衔接提示。
- `docs/CODEBASE_GUIDE.md`：更新 `writing_rules.py` 模块说明，补充 `detect_writing_genre` 与文体/语言质量职责。

## 4. 验证与测试结果

- 定向单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_writing_requirements.py" -v` → **23 项通过（OK）**。
- 全量单测（已设置 `UNIPUS_TEST_CHROMEDRIVER`）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **759 项全部通过（OK，0 skipped，含全部无头 Chrome DOM 用例）**。
- 换行符核对：全部新增与修改文件均为纯 LF。
- 重新打包 exe：先将 `dist\UnipusAI-Helper-Redo-FastStartup` 下的 `config.json` 与 `logs` 备份到 `logs\dist-backup\20261215_writing_prompt\`；运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 构建成功并通过离线 `--smoke-test`（Torch `2.15.0+cpu`，Whisper `20250625`）；`config.json` 哈希校验与备份一致，`logs` 已恢复回发布目录。
- **未运行**：真实账号实测写作题打分（需用户下次运行真实写作任务观察成稿自然度与平台评分变化）。

## 5. 后续注意事项与待办

- 下次遇到写作题实测时，可在日志里核对 `AI回答:` 的分段、流畅度以及是否不再出现生硬拼接或套话堆砌，并对比平台评语和得分变化。
- 新版 Publish 课程的写作题也复用 `PromptBuilder.build`，本次提示词增强对其同样生效。
