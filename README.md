# scix-reader-notes

从玻尔（Bohrium / 科学空间）桌面客户端阅读器的本地 SQLite 数据中导出 PDF 高亮、批注、笔记与阅读进度，生成每篇文档一个 Markdown 文件以及 `index.md` 总览。

## 功能

- 只读打开 SQLite（`mode=ro` + `PRAGMA query_only=ON`），不写入原库。
- 自动发现或手动指定 `reader.sqlite3`（reader-v3 文档/解析库）与 `reader-library.sqlite3`（书库元数据与阅读进度），按文档哈希合并。
- 导出字段：标题、作者、文件名/路径、阅读进度（百分比 + 当前页/总页数）、按页排序的批注（颜色、选中文字、备注、类型、时间/更新时间、位置）。
- 支持 `--since`、`--limit`、`--doc` 过滤与 `--json` 统计输出；人类可读摘要只打印数量。
- 兼容未来/其它版本的批注存储：`library_rows` 中的批注类 `kind` 行，以及表名含 annotation / highlight / note / comment / markup / mark 的显式批注表（按列名同义词映射）。
- 空库、缺表、缺列、无效 JSON、异常页码/时间等会给出友好提示或跳过计数，不抛未处理异常。
- 仅用 Python 标准库。

## 快速开始

```bash
# 1) 先复制快照（连同 -wal/-shm 如存在），避免锁定正在使用的客户端库
mkdir -p _scratch/db-snapshot
cp "<用户目录>/.bohrium/desktop/prod/reader-v3/reader.sqlite3" _scratch/db-snapshot/reader-v3.sqlite3
cp "%APPDATA%/com.bohrium.scix/reader-library.sqlite3" _scratch/db-snapshot/reader-library.sqlite3

# 2) 导出到临时目录
py -3 scripts/reader_notes.py \
  --db _scratch/db-snapshot/reader-v3.sqlite3 \
  --db _scratch/db-snapshot/reader-library.sqlite3 \
  --out-dir _scratch/real-export

# 3) 只看统计（不打印标题/批注正文）
py -3 scripts/reader_notes.py \
  --db _scratch/db-snapshot/reader-v3.sqlite3 \
  --db _scratch/db-snapshot/reader-library.sqlite3 \
  --out-dir _scratch/real-export --json
```

省略 `--db` 时会自动查找常见路径：

- `<用户目录>/.bohrium/desktop/prod/reader-v3/reader.sqlite3`
- `%APPDATA%/com.bohrium.scix/reader-library.sqlite3`
- `~/.config/com.bohrium.scix/reader-library.sqlite3`
- `~/Library/Application Support/com.bohrium.scix/reader-library.sqlite3`

## 参数

| 参数 | 说明 |
| --- | --- |
| `--db PATH` | SQLite 数据库路径，可重复；省略时自动发现。 |
| `--out-dir DIR` | 输出目录，默认 `./scix-reader-notes-out`。 |
| `--since DATE` | 只保留该时间之后的批注/文档；支持日期、ISO 时间、时区偏移；无时间批注会被过滤。 |
| `--limit N` | 最多导出 N 篇文档（按最近阅读/批注时间倒序）。 |
| `--doc TEXT` | 按标题、作者、文件名、路径或文档 ID 子串过滤；可重复，任一匹配。 |
| `--json` | 标准输出打印 JSON 统计（不含标题、批注正文等真实内容）。 |

## 输出

- `index.md`：导出时间、数据源、文档数、有批注文档数、批注总数、文档表格（链接/作者/进度/批注数/文件名）。
- `<文档标题>-<ID前8位>.md`：每篇文档一个文件；无批注文档也会导出并提示“该文档暂无高亮或批注。”
- 批注按页码升序；颜色归一化为如 `黄色（#ffd400）`；时间统一显示为 UTC。

退出码：

- `0`：导出完成（允许 0 条批注，会有提示）。
- `2`：数据库未找到/不存在/不是有效 SQLite/没有可读数据表。
- `3`：库为空、表无法识别，或筛选后没有文档（仍写空 `index.md`）。
- `130`：被中断。

## 测试与体检

```bash
py -3 -m unittest discover -s tests -v
py -3 ../scix-skill-lint/scripts/skill_lint.py .
```

测试只使用合成 SQLite fixture（中文、多色、多文档、空库、缺列、异常值、自动发现合并、CLI 参数），不包含真实读者数据。真实库冒烟请使用快照，结果只记录数量统计。

## 当前实测结论（2026-12-18，客户端 0.11.11）

- `reader.sqlite3` 只有文档、文件、工作区、根目录、解析任务、资源句柄等表，没有批注表或阅读进度列。
- `reader-library.sqlite3` 是 `library_rows(kind, scope, key, payload)`，实测 `kind` 只有 `account`、`binding`、`document`；`document` 行包含标题、作者、页数与 `resumePage`/`lastPage`/`lastReadAt` 等进度信息，但没有批注行。
- 因此当前真实快照冒烟结果为：退出码 `0`，10 篇文档，0 条批注（详见 `output/verification-summary.json`）。脚本对后续版本可能出现的批注表/批注行已做兼容解析，但真实批注 schema 尚未在本机实测。
- 详见 `references/schema-notes.md`。

## 目录结构

```text
scix-reader-notes/
├── SKILL.md                 # Skill 入口与工作流
├── README.md
├── LICENSE                  # MIT
├── .gitignore
├── scripts/
│   ├── reader_notes.py      # 主 CLI
│   └── README.md
├── references/
│   └── schema-notes.md      # 表/列/关系与版本差异
├── tests/
│   └── test_reader_notes.py
├── output/                  # 仅数量统计与校验报告
└── _scratch/                # 快照与真实导出（不进版本库）
```

## 隐私与只读提醒

- 请只对快照运行，不要指向客户端正在写的原库。
- 真实导出的 Markdown（含书名、作者、批注文字）只留在 `_scratch/` 或临时目录，不要提交到 GitHub、云端 Skill 包或公开报告；`.gitignore` 已排除 `_scratch/` 与 `*.sqlite*`。
- `output/` 只保存数量统计、字段完整性与退出码。
- 本 Skill 不访问网络，不修改数据库，也不读取 WebView 的 IndexedDB/LocalStorage。

## 限制

- 数据库结构可能随客户端版本变化；当前版本没有 SQLite 批注表，能导出的是文档清单与阅读进度。
- 对批注表采用列名同义词启发式映射，不保证覆盖未来所有字段命名；缺列时跳过对应字段/行并提示。
- 按库中存储的页码原样展示，不做 0/1 基准转换；非数字页码归为“页码未知”。
- 时间统一按 UTC 展示；无法解析时显示“未知”。
- WebView LocalStorage 中的阅读百分比不读取，百分比由页数计算。

## License

MIT，见 [LICENSE](LICENSE)。
