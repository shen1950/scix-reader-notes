---
name: scix-reader-notes
description: "当用户要把玻尔桌面客户端阅读器的 PDF 高亮、批注、笔记与阅读进度从 SQLite 库导出为 Markdown 时使用；支持指定数据库、按时间/文档/数量过滤和统计输出，不用于从 PDF 重新提取正文或 OCR、不用于创建或修改批注，也不用于其他阅读器或笔记软件。"
---

# 玻尔阅读器批注导出（scix-reader-notes）

把玻尔（Bohrium / 科学空间）桌面客户端阅读器的本地 SQLite 数据导出为可读的 Markdown 阅读笔记：每篇文档一个 `.md`，外加一个 `index.md` 总览。

## 何时使用

适用场景：

- 用户想备份、整理或迁移玻尔阅读器里的 PDF 高亮、划线、批注、备注和阅读进度。
- 用户给出阅读器数据库文件（`reader.sqlite3` 或 `reader-library.sqlite3`），要求导出为 Markdown。
- 用户需要按时间、文档名/作者/ID 或数量筛选批注，或需要一份不含正文的统计结果（`--json`）。

非触发边界：

- 不用于从 PDF 重新提取正文、OCR、翻译或生成新的 PDF 批注。
- 不用于修改、删除或写入阅读器数据库；本 Skill 只读。
- 不用于 Zotero、BookxNote、PDF.js 或其他笔记软件的存储格式。
- 不用于把真实读者的批注上传到任何在线服务。

## 工作流

1. **确认数据库位置**。常见候选路径（省略或传 `--db` 时脚本会自动发现存在的那几个）：
   - `<用户目录>/.bohrium/desktop/prod/reader-v3/reader.sqlite3`（reader-v3 文档/解析库）
   - `%APPDATA%/com.bohrium.scix/reader-library.sqlite3`（书库元数据与阅读进度）
   - macOS 等其它平台还会检查 `~/.config/com.bohrium.scix/` 与 `~/Library/Application Support/com.bohrium.scix/`。
2. **先复制快照，再读取**。不要直接对正在使用的原库做探查或导出：
   - 把目标 `.sqlite3` 连同同名的 `-wal`、`-shm`（如果存在）复制到临时目录，例如 `_scratch/` 或系统临时目录。
   - 脚本只用 SQLite URI `mode=ro` 打开，并设置 `PRAGMA query_only = ON`，不会写入原库；但快照能避免客户端占用/锁库。
3. **确认表结构**。可参考 `references/schema-notes.md`。玻尔客户端版本升级可能改表；当前实测版本的两个 SQLite 库并不存在批注表（详见限制）。
4. **运行导出脚本**（标准库即可，无第三方依赖）：

   ```bash
   py -3 <skill-dir>/scripts/reader_notes.py \
     --db <snapshot>/reader.sqlite3 \
     --db <snapshot>/reader-library.sqlite3 \
     --out-dir <临时输出目录>
   ```

   也可以省略 `--db`，让脚本自动发现本机常见路径。输出目录不要指向版本库跟踪目录。
5. **读取结果**。看 `index.md` 的总览与统计，再查看每篇文档的 Markdown。命令行只打印数量统计，不打印标题或批注正文。

## 参数

| 参数 | 说明 |
| --- | --- |
| `--db PATH` | 阅读器 SQLite 数据库路径；可重复传入，合并 `reader-v3` 与 `reader-library` 的元数据/进度/批注。省略时自动发现常见路径。 |
| `--out-dir DIR` | 输出目录，默认 `./scix-reader-notes-out`，不存在会创建。 |
| `--since DATE` | 只保留该时间之后的批注/文档；支持 `2026-01-01`、`2026-01-01T12:00:00Z`、带时区偏移的 ISO 时间。无时间批注在带 `--since` 时会被过滤掉。 |
| `--limit N` | 最多导出 N 篇文档，按最近阅读/批注时间倒序。 |
| `--doc TEXT` | 按文档标题、作者、文件名、路径或文档 ID 的子串过滤（不区分大小写）；可重复传入，任一匹配即可。 |
| `--json` | 标准输出打印 JSON 统计；不包含标题、批注正文等真实内容。 |

## 输出格式

- `index.md`：导出时间、数据源、文档数、有批注文档数、批注总数，以及每篇文档的链接、作者、阅读进度、批注数和文件名。
- `<文档标题>-<ID前8位>.md`：每篇文档一个文件，包含：
  - 标题、文档 ID、作者、文件名/路径、来源与阅读进度（百分比 + 当前页/总页数）；
  - 按页码升序排列的批注；每条含颜色（常见颜色归一化为“黄色（#ffd400）”这类形式）、选中文字、备注、类型、时间（UTC）；有位置字段时也会附上位置；
  - 没有任何批注的文档仍会导出，并写明“该文档暂无高亮或批注。”
- 标准输出：人类可读模式只打印一行数量统计与提示；`--json` 输出结构化统计（`summary` 字段）。

退出码：

| 退出码 | 含义 |
| ---: | --- |
| `0` | 导出完成（允许 0 条批注；会给出友好提示）。 |
| `2` | 没有找到数据库、数据库路径不存在、文件不是有效 SQLite 或没有可读数据表。 |
| `3` | 数据库可读但库为空、表结构无法识别，或筛选后没有任何文档；仍会写入空的 `index.md`。 |
| `130` | 被用户中断。 |

## 只读与隐私

- **只读**：脚本只用 `mode=ro` 与 `PRAGMA query_only=ON` 打开数据库；请始终对快照运行，不要锁定正在使用的客户端库。
- **真实内容不出项目**：真实导出的 Markdown、数据库快照、JSON 统计输出只放在 `_scratch/` 或临时目录；本项目的 `.gitignore` 已排除 `_scratch/` 与 `*.sqlite*`。
- **不要**把真实书名、作者、批注文字、选中文字或带用户名的文件路径贴进公开仓库、云端 Skill 包、README、references、tests 或 `output/` 报告；`output/` 只放数量统计、字段完整性与退出码。
- `--json` 与人类可读摘要都不打印批注正文或标题；文件路径只在本地导出的 Markdown 中出现。

## 限制

- **SQLite 结构随客户端版本变化**：实测桌面端 0.11.11 的两个 SQLite 库没有高亮/批注表；`reader-library.sqlite3` 的 `library_rows` 只存 `account`、`binding`、`document` 三类行。当前版本可能在 WebView 前端保存部分状态，脚本不读取 WebView IndexedDB/LocalStorage。
- **批注兼容性**：脚本为未来/其它版本预留了两种读取方式：
  1. `library_rows` 中出现批注类 `kind`（如 `annotation`、`highlights`、`notes`、`reader_notes` 等）时，解析其 JSON（支持单条或 `annotations`/`highlights`/`items`/`notes` 列表）；
  2. 数据库中如果存在名字含 annotation / highlight / note / comment / markup / mark 的显式表，按列名同义词自动映射（文档哈希、页码、颜色、选中文字、备注、时间等），缺列时跳过对应字段或行并提示。
- **阅读进度**：优先使用 `resumePage`/`currentPage`/`lastPage` 与 `pageCount` 计算百分比；显式 `percent` 字段优先。WebView LocalStorage 中的同步百分比不读取。
- **页码基准**：按库中存储的页码原样使用，不做 0/1 基准转换；非数字页码显示为“页码未知”。
- **时间**：统一归一化到 UTC 展示；数字时间戳按秒/毫秒自动判断；无法解析的时间显示“未知”。
- **异常数据**：空选中文字且无备注的行、无法解析的 JSON 行会跳过并计入 `skipped_rows` / `invalid_json_rows`，不会中断整体导出。
