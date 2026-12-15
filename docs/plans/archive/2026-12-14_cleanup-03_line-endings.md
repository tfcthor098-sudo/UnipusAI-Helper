# 整理 03：工作区换行符不统一

- **日期**：2026-12-14
- **基线**：`feat/fast-startup-and-study-features` @ `8e34084`
- **状态**：**已完成**（2026-12-14），执行记录见 [交接 2026-12-14_04](../handoff/2026-12-14_04_line-endings-lf.md)。执行时对方案做了两处修正：
  1. `git add --renormalize .` 会把**所有**已跟踪文件的工作区内容加进暂存区，包括别人未提交的 `GEMINI.md`。实际执行时排除了它：`git add --renormalize -- . ':(exclude)GEMINI.md'`。
  2. 文件转成 LF 后变短，索引里缓存的大小对不上，`git status` 会把 112 个文件误报为「已修改」（`git diff` 为空）。因此 `scripts/normalize_eol.py` 转换后会对这些文件重新 `git add` 一次：只刷新缓存，索引内容不变。
- **系列**：[01 巨型函数与超大文件](2026-12-14_cleanup-01_giant-functions.md) → [02 AISolver mixin 的跳转与测试桩](2026-12-14_cleanup-02_solver-mixin-lookup.md) → 本文（03）
- **建议顺序**：03 → 02 → 01。本文最小，而且和另外两份互不依赖，可以先做。
- **和拆分的关系**：没有关系。这个问题拆分前就存在，只是这两次修复时顺带遇到。

---

## 1. 现状（事实）

**配置**

- `core.autocrlf=true`，来自 Git for Windows 的系统级配置（`C:/Program Files/Git/etc/gitconfig`），不是仓库里设的。
- `.gitattributes` 只有两条：`*.sh text eol=lf`、`*.command text eol=lf`（macOS 启动脚本）。
- 没有 `.editorconfig`。

**`git ls-files --eol` 统计**（186 个已跟踪文件）

| 索引（提交里） | 工作区 | 文件数 |
| --- | --- | ---: |
| LF | CRLF | 112 |
| LF | LF | 67 |
| LF | 混合 | 1（`.gitignore`） |
| 二进制 | 二进制 | 5（`docs/images/*.png`） |
| 空文件 | 空文件 | 1（`unipus_helper/__init__.py`） |

- **提交里的内容全部是 LF**，没有一个 CRLF 文件进了索引。
- 工作区里的 `.py` 有 52 个 CRLF、44 个 LF。例如 `page_flow.py`、`parser_strategies.py`、`prompt_builder.py` 是 CRLF，`answer_executor.py`、`reading_context.py`、`writing_rules.py` 是 LF。`.md` 有 8 个 CRLF、18 个 LF；`.qml` 有 15 个 CRLF、1 个 LF。
- **推断**：checkout 时 `autocrlf=true` 会把文件转成 CRLF；之后被工具整体重写过的文件（Claude 的 Write 工具、部分脚本）变成了 LF，git 在下次 checkout 这些文件之前不会再转回去。

## 2. 实际影响

**先说不受影响的部分（在临时仓库里实测过，条件同样是 `autocrlf=true`）**

- 把一个 LF 文件整体改成 CRLF：`git status` 会显示 ` M`，但 `git diff --stat` 是空的。
- 文件里混用 CRLF 和 LF，再加一行：`git diff` 只显示新加的那一行。
- `git add` 之后索引仍是 LF。

也就是说，**提交内容不会被换行符弄脏**，程序运行也不受影响：Python、QML、PowerShell 都能读两种换行。

**实际的代价在编辑这一侧**

1. **脚本化编辑要先看文件的换行符**：按字节替换、正则多行匹配时，CRLF 文件里每行末尾多一个 `\r`。本次会话用 Python `Path.write_text` 改 `answer_executor.py` 时，Windows 下默认写出 CRLF，整个文件从 LF 变成了 CRLF。我发现后又改回去了。按上面的实验，这一步其实不会进提交，但当时只能先停下来排查。
2. **`git status` 会出现「已修改但 diff 为空」的文件**：和 Gemini 一起改仓库时，这种文件看起来像是别人改过，容易被误判成「不要碰」或者「要还原」。
3. **提交时会有噪音警告**：`git add` LF 文件时会打印 `LF will be replaced by CRLF the next time Git touches it`。

**结论**：优先级**低**。不影响运行，也不影响提交内容，但会持续给编辑工具和协作添小麻烦。

## 3. 方案：工作区统一成 LF

**为什么选 LF 而不是 CRLF**

- 索引本来就全是 LF，统一成 LF 后索引一个字节都不用改，只需要动工作区。
- 新建文件的工具（Write）写出来的是 LF，`*.sh` / `*.command` 已经要求 LF。
- Python、QML、PowerShell、PyInstaller 都不在乎换行符。
- 仓库里没有跟踪的 `.bat` / `.cmd`（已确认，只有一个 `build_windows.ps1`）。用户自己的 `启动U校园助手.bat` 没有被跟踪，不受影响。以后如果要跟踪 `.bat`，单独给它加 `eol=crlf`。

**要改的文件**

`.gitattributes`（保留原有两条，加在前面）：

```gitattributes
* text=auto eol=lf
*.bat text eol=crlf
*.cmd text eol=crlf
*.png binary
*.ico binary

# 启动脚本必须是 LF，否则 macOS 上会报 bad interpreter: /bin/bash^M
*.sh text eol=lf
*.command text eol=lf
```

`.editorconfig`（新增，只管换行符，不加 `charset`、`trim_trailing_whitespace` 之类会顺手改内容的规则）：

```ini
root = true

[*]
end_of_line = lf

[*.{bat,cmd}]
end_of_line = crlf
```

**步骤**（这是批量改文件的操作，影响范围和回退办法写在下面）

1. **前置检查**：先和用户、Gemini 确认没有进行中的编辑。`git status` 应该只剩已知的未提交改动（基线时是 `GEMINI.md`）和用户的未跟踪文件。
2. 写入上面两个文件，然后执行 `git add --renormalize .`，再看 `git status`。**预期只出现 `.gitattributes` 和 `.editorconfig`**，因为索引已经是 LF。如果有别的文件被标成修改，就停下来排查，不要提交。
3. **转换工作区**：只处理「已跟踪、文本、当前没有未提交改动」的文件，用脚本把 CRLF 字节替换成 LF。跳过有未提交改动的文件（例如 `GEMINI.md`），留给改它的人自己处理。不要用 `git rm --cached -r . && git reset --hard` 这类命令，它会冲掉别人的未提交改动。
4. **验证**：
   - `git ls-files --eol | grep -v "w/lf"`：只应剩下二进制、空文件和第 3 步跳过的文件。
   - `git status`：除了这两个新文件和原有的未提交改动，没有别的变化。
   - 全量单测（基线 580 项）。
   - 重打 exe，跑 `--smoke-test`。理论上不受影响（`build_windows.ps1` 在工作区里本来就是 LF），但被转换的 `.py`、`.qml` 都会进包，所以要跑一遍确认。
5. 提交 `.gitattributes` 和 `.editorconfig`，推送到 fork。工作区的转换不产生提交内容。
6. 在 `AGENTS.md` 的「代码交付」里加一句：「仓库统一 LF。用脚本改文件时用 `open(..., newline='')` 读、`newline='\n'` 写，不要用默认的 `Path.write_text`。」`GEMINI.md` 有别人未提交的修改，先不动，等对方提交后再同步。

**回退**

- 索引没变，提交历史也不受影响。`git revert` 那一个提交就能撤掉规则。
- 工作区转成 LF 之后不需要转回去，两种换行对运行没有区别。确实要恢复 CRLF 的话，在干净的工作区上去掉规则，再重新 checkout 对应文件即可。

**其他副本**

- 用户和 Gemini 的工作区拉到这个提交后，旧文件的换行符不会自动变，下次 checkout 到这些文件时才会变成 LF。也可以跑第 3 步的同一个脚本立即转换。

## 4. 可选护栏

新增一个测试，检查已跟踪的 `*.py`、`*.qml`、`*.md` 在工作区里不含 `\r\n`。有人用默认的 `write_text` 把文件改成 CRLF 时，单测会立刻报出来。

代价：如果有人在 `.gitattributes` 生效之前克隆了仓库、还没 checkout 这些文件，这个测试会失败。所以等所有工作副本都转换完再加。

## 5. 验收标准

- `git ls-files --eol` 的工作区一列除二进制、空文件外全部是 `w/lf`（第 3 步跳过的文件除外，并且在交接文档里列明）。
- `git status` 不再出现「已修改但 diff 为空」的文件。
- 全量单测通过；已重打 exe，`--smoke-test` 退出码为 0。
- `AGENTS.md` 已加上脚本写文件的约定；`docs/handoff/` 已有工作记录。
