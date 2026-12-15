---
name: split-module
description: UnipusAI-Helper 的代码体量超预算与拆分流程。tests/test_code_size_budget.py 报「超过默认上限 / 超过登记上限 / 调低到 / 从预算表里删掉这条」，要改 scripts/size_budget.json，用户要求拆分某个文件或函数、写拆分方案，或问哪些文件该拆时使用。
---

# 代码体量超预算与拆分

流程本体在仓库文档里（Gemini 也按同一份走），这里只做入口，不重复内容：

1. 先读 `AGENTS.md`「代码体量与拆分」和 `docs/SPLITTING.md`。
2. 跑 `.venv\Scripts\python.exe scripts\size_report.py` 看预算核对结果和拆分候选（行数 × 近期修改次数）。
3. 测试因超预算失败时：
   - 当次业务改动照常完成，不在同一个提交里拆；
   - 在 `scripts/size_budget.json` 登记或调高上限（文件 +100 行、函数 +30 行），`reason` 写明原因；
   - 交付时告诉用户超了哪里、近期修改次数，问要不要拆。
4. 测试因「余量过大 / 回到默认上限以内 / 条目已不存在」失败时：只按提示调低或删掉预算表里那一条，这不算行为改动。
5. 用户同意拆分后：先在 `docs/plans/` 写方案，再按 `docs/SPLITTING.md` 第四、五节执行，每步单独提交。
