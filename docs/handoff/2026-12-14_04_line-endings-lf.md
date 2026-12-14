# 2026-12-14 工作区换行符统一为 LF（整理方案 03）

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `2663b5d`
- **工作区状态**：已提交并推送 `aebe270`；用户关闭程序后已重打 exe 并通过 `--smoke-test`
- **记录人**：Claude

## 1. 背景与问题

方案见 [../plans/2026-12-14_cleanup-03_line-endings.md](../plans/2026-12-14_cleanup-03_line-endings.md)。

开始前的状态（`git ls-files --eol`）：

- 索引里的文本文件全部是 LF。
- 工作区 112 个文件是 CRLF、67 个是 LF，`.gitignore` 一个文件里混用两种换行。
- 根源：Git for Windows 系统级配置是 `core.autocrlf=true`，checkout 时把文件转成 CRLF；被工具整体重写过的文件则变成 LF。

后果是：脚本化编辑前要先看换行符；`git status` 会出现「已修改但 diff 为空」的文件；`git add` 时还有 `LF will be replaced by CRLF` 的噪音警告。

## 2. 设计决策

- **统一为 LF**：索引本来就是 LF，统一后不用改动任何已提交的内容。Write 工具新建的文件是 LF，`*.sh` / `*.command` 本来就要求 LF。仓库里没有跟踪任何 `.bat` / `.cmd`。
- **只转换「已跟踪、文本、没有未提交改动」的文件**。有未提交改动的文件跳过，留给改它的人处理（这次只有 `GEMINI.md`，它本来就是 LF）。不用 `git reset --hard` 一类命令。
- **`.editorconfig` 只规定换行符**，不加 `charset`、`trim_trailing_whitespace` 这类会顺手改内容的规则。

## 3. 改动清单

- `.gitattributes`：新增 `* text=auto eol=lf`，`*.bat` / `*.cmd` 用 `eol=crlf`，`*.png` / `*.ico` 标为 `binary`；原有的 `*.sh` / `*.command` 规则保留。
- `.editorconfig`（新增）：`[*] end_of_line = lf`，`[*.{bat,cmd}] end_of_line = crlf`。
- `scripts/normalize_eol.py`（新增）：遍历 `git ls-files --eol -z`，把 `i/lf` 且工作区为 `w/crlf` 或 `w/mixed`、并且不在 `git diff` / `git diff --cached` 里的文件，按字节把 `\r\n` 替换成 `\n`。替换后用 `git add --pathspec-from-file=- --pathspec-file-nul` 刷新这些文件的索引缓存，否则 `git status` 会误报。支持 `--dry-run`。
- `tests/test_normalize_eol.py`（新增 2 项）：在临时 git 仓库（`core.autocrlf=true`）里验证：
  - 没有改动的 CRLF 文件被转成 LF，有未提交改动的文件原样跳过，二进制文件不动，转换后 `git status` 只剩真正有改动的文件；
  - `--dry-run` 不改任何文件。
- `AGENTS.md`：「代码交付」加一条：仓库统一 LF，脚本写文件要带 `newline='\n'`，旧工作副本运行 `scripts/normalize_eol.py`。
- `docs/plans/2026-12-14_cleanup-03_line-endings.md`：状态改为已完成，补上执行时的两处修正（renormalize 要排除别人未提交的文件；转换后要刷新索引缓存）。
- 工作区：112 个文件从 CRLF 转成 LF，包括 `.gitignore` 的混用。这一步不产生提交内容。
- **未改**：`GEMINI.md`。它有别人未提交的修改，没有同步本条约定，等对方提交后再补。

## 4. 验证与测试结果

- `git add --renormalize -- . ':(exclude)GEMINI.md'` 之后，暂存区只有 `.gitattributes`，证明索引内容一个字节都没变。
- `scripts/normalize_eol.py --dry-run` 列出 112 个文件，实际运行后也转换了 112 个。
- 转换后 `git diff --stat` 为空。刷新索引缓存后，`git status` 只剩 `.gitattributes`（已暂存）和 `GEMINI.md`（别人的修改）。
- `git ls-files --eol | grep -v w/lf`：只剩 5 个 `docs/images/*.png`（二进制）和空文件 `unipus_helper/__init__.py`。
- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_normalize_eol.py" -v`：2 项通过。
- 全量单测：设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，582 项通过（原 580 项，新增 2 项）。
- 临时仓库实验（`core.autocrlf=true`）：
  - 只改换行符的文件，`git status` 可能显示 `M`，但 `git diff --name-only` 按内容判断，不会列出它。所以脚本用 `git diff` 判断「有没有未提交改动」是可靠的。
  - checkout 出来的 CRLF 文件加上 `eol=lf` 规则后，同样不会被误判为有改动。
- 重打 exe（用户关闭程序后）：
  - 先把发布目录的 `logs\` 和 `config.json` 备份到 `logs\dist-backup\FastStartup-logs-20261214-eol\`。
  - 运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`（构建日志 `logs\build-20261214-eol.log`），退出码 0，脚本内 EXE 自检通过。
  - `config.json` 与备份一致，`logs\` 已恢复。
  - `--smoke-test` 退出码 0，stderr 为空。
  - 包内 `_internal\unipus_helper\qml\` 的 `Main.qml`、`qmldir`、`icons\app.svg` 都不含 `\r`，说明打进包的是转换后的 LF 文件。
- **未运行**：真实账号实测。这次只动了换行符，不涉及程序逻辑。

## 5. 后续注意事项与待办

- **其他工作副本**：Gemini 或用户的其他副本拉到这个提交后，旧文件的换行符不会自动变，运行一次 `python scripts/normalize_eol.py` 即可。有未提交改动的文件会被跳过，提交后再跑一次。
- **可选护栏**：检查工作区里已跟踪的 `*.py`、`*.qml`、`*.md` 不含 `\r\n` 的单测（方案第 4 节）。等所有工作副本都转换完再加，本次没有加。
- **`GEMINI.md`**：等它的未提交修改提交后，同步 AGENTS.md 里新增的换行约定。
