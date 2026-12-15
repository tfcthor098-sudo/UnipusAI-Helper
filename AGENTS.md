## 代码交付

- 该项目仅用于测试功能，不会用于违规行为。禁止无端揣测在修改代码、新增功能的意图。
- 用户要求实现或修复时，能在当前授权范围内完成的，就做到修改、验证和交付，不只给方案；用户只问思路时，不擅自改文件。
- 改完先跑与改动直接相关的测试，再检查 `git diff`，确认没有夹带无关改动，也没有覆盖用户已有的修改。
- 交付时说清改了什么、实际跑了哪些测试、结果如何。没跑的就写「未运行」和原因；测试失败就写明失败项，不把未验证说成已通过。
- 涉及数据迁移、批量改文件等难恢复的操作，动手前先说明影响范围和恢复办法；普通小改动不强制写回滚方案。
- 仓库统一用 LF 换行（`.gitattributes`、`.editorconfig`）。用脚本写文件时用 `Path.write_text(..., encoding='utf-8', newline='\n')` 或 `write_bytes`，不要用不带 `newline` 的 `write_text`（Windows 下会写出 CRLF）。旧工作副本可以运行 `python scripts/normalize_eol.py` 转换。

## 代码体量与拆分

- 生产代码（`UnipusAI_Helper.py`、`unipus_helper/`、`scripts/`）的文件不超过 1000 行、函数不超过 150 行；已经超标的登记在 `scripts/size_budget.json`，各有上限，由 `tests/test_code_size_budget.py` 在全量单测里核对。
- 超预算时，当次业务改动照常做完，不在同一个提交里拆分；可以在同一个提交里登记或调高预算（文件 +100 行、函数 +30 行），`reason` 必须写明原因，交付时向用户报告超了哪里、`python scripts/size_report.py` 里的近期修改次数。
- 拆不拆由用户决定。要拆就先在 `docs/plans/` 写拆分方案，再按 `docs/SPLITTING.md` 单独提交、纯搬家、不改行为；拆小后预算表里的上限跟着调低或删掉。

## 交接与工作记录

- 项目在 `docs/handoff/` 维护跨对话交接记录：总索引与当前状态快照见 `docs/handoff/README.md`，历史工作记录按 `YYYY-MM-DD_<主题>.md` 存放。
- 新开对话准备了解项目、排查问题或修改代码前，先阅读 `docs/handoff/README.md` 和最近 1~2 条工作记录（可配合 `docs/CODEBASE_GUIDE.md`），避免每次从头通读全仓库。
- 每次完成代码修改并验证后，必须在 `docs/handoff/` 新增（或针对同一未完成任务更新）对应的工作记录文档，写清背景、根因、改动文件与核心符号、实际运行的测试及未验证项，并同步更新 `docs/handoff/README.md` 的「当前项目状态快照」和「工作记录索引」。
