# 玻尔阅读器本地库结构说明（2026-12-18 实测）

> 本文件只记录表、列、关系与版本差异，不包含真实书名、作者、批注文字或路径。
> 实测客户端版本：玻尔·科学空间 `0.11.11`（Windows 桌面端）。数据库均以快照只读方式检查。

客户端安装目录下存在 `scix.exe`，其中内嵌的 SQL 片段与实测两份库结构一致。阅读器的本地 SQLite 数据分为两份：

- **reader-v3 文档库**：`<用户目录>/.bohrium/desktop/prod/reader-v3/reader.sqlite3`
  - `PRAGMA user_version = 4`，`journal_mode = delete`（实测无 WAL/SHM）。
- **reader-library 书库**：`%APPDATA%/com.bohrium.scix/reader-library.sqlite3`
  - `PRAGMA user_version = 1`，`journal_mode = delete`。

原生库不应直接写入；脚本用只读 URI 打开快照。

## 1. reader.sqlite3

### `reader_workspaces`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `workspace_id` | TEXT | PRIMARY KEY NOT NULL |

### `reader_roots`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `root_id` | INTEGER | PRIMARY KEY AUTOINCREMENT |
| `workspace_id` | TEXT | NOT NULL, REFERENCES `reader_workspaces(workspace_id)` ON DELETE CASCADE |
| `root_identity_key` | TEXT | NOT NULL |
| `native_locator` | TEXT | NOT NULL |
| `display_path` | TEXT | NOT NULL |

附加约束：`UNIQUE(workspace_id, root_identity_key)`。

### `reader_documents`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `hash` | TEXT | PRIMARY KEY NOT NULL |
| `parse_status` | TEXT | NOT NULL |
| `parser_recipe` | TEXT | NOT NULL |
| `revision` | TEXT | 可空 |
| `title` | TEXT | 可空 |
| `error_code` | TEXT | 可空 |
| `error_json` | TEXT | 可空 |

### `reader_files`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `root_id` | INTEGER | NOT NULL, REFERENCES `reader_roots(root_id)` ON DELETE CASCADE |
| `relative_path` | TEXT | NOT NULL |
| `hash` | TEXT | NOT NULL, REFERENCES `reader_documents(hash)` |
| `source_size_bytes` | INTEGER | NOT NULL DEFAULT -1 |
| `source_mtime_ns` | INTEGER | NOT NULL DEFAULT -1 |

主键：`(root_id, relative_path)`。

### `reader_resource_handles`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `resource_id` | TEXT | PRIMARY KEY NOT NULL |
| `kind` | TEXT | NOT NULL |
| `identity_key` | TEXT | NOT NULL UNIQUE |
| `document_hash` | TEXT | NOT NULL |
| `revision` | TEXT | NOT NULL |
| `chunk_recipe_key` | TEXT | NOT NULL |
| `block_id` | TEXT | NOT NULL |
| `chunk_content_key` | TEXT | NOT NULL |

### `reader_pdf_translation_tasks`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `document_hash` | TEXT | NOT NULL, REFERENCES `reader_documents(hash)` ON DELETE CASCADE |
| `source_revision` | TEXT | NOT NULL |
| `profile_key` | TEXT | NOT NULL |
| `target_language` | TEXT | NOT NULL |
| `page_contract` | TEXT | NOT NULL |
| `token` | TEXT | NOT NULL |
| `status` | TEXT | NOT NULL |
| `output_json` | TEXT | 可空 |
| `updated_at` | INTEGER | NOT NULL |

主键：`(document_hash, source_revision, profile_key, target_language, page_contract)`。

### `reader_parse_tasks`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `document_hash` | TEXT | PRIMARY KEY NOT NULL, REFERENCES `reader_documents(hash)` ON DELETE CASCADE |
| `parser_recipe` | TEXT | NOT NULL |
| `state` | TEXT | NOT NULL |
| `reason` | TEXT | NOT NULL |
| `priority` | TEXT | NOT NULL |
| `attempt_count` | INTEGER | NOT NULL DEFAULT 0 |
| `next_attempt_at_ms` | INTEGER | 可空 |
| `last_error_code` | TEXT | 可空 |
| `lease_id` | TEXT | 可空 |
| `updated_at_ms` | INTEGER | NOT NULL |

索引：`reader_parse_tasks_due_idx(state, next_attempt_at_ms, priority, updated_at_ms)`。

### 关系

- `reader_workspaces.workspace_id` 1 → N `reader_roots.workspace_id`
- `reader_roots.root_id` 1 → N `reader_files.root_id`
- `reader_documents.hash` 1 → N `reader_files.hash`、`reader_pdf_translation_tasks.document_hash`、`reader_parse_tasks.document_hash`
- `reader_resource_handles.document_hash` 指向文档哈希（表内未声明外键）
- 文档标题取 `reader_documents.title`，文件相对路径取 `reader_files.relative_path`，根路径取 `reader_roots.display_path`

**注意**：该库没有高亮、批注、笔记或阅读进度列。

## 2. reader-library.sqlite3

仅有 1 张表：

```sql
CREATE TABLE library_rows (
  kind TEXT NOT NULL,
  scope TEXT NOT NULL,
  key TEXT NOT NULL,
  payload TEXT NOT NULL,
  PRIMARY KEY (kind, scope, key)
);
```

`payload` 为 JSON 字符串。实测客户端版本中 `kind` 只观察到三类：

| `kind` | 作用 | payload 主要字段（仅列名） |
| --- | --- | --- |
| `account` | 账号级状态 | `deviceRemovedLocalFileIds`、`legacyRemovalUpgradeAt` |
| `binding` | 本地文件/会话绑定 | `localFileId`、`pendingSessionId`、`presentationId`、`sessionIds` |
| `document` | 文档元数据与阅读进度 | `documentHash`、`localFileId`（部分版本）、`title`、`displayTitle`、`displayTitleCustom`、`authors`、`fileName`、`absolutePath`、`abstract`、`doi`、`arxivId`、`journal`、`publishedDate`、`addedAt`、`lastOpenedAt`、`lastReadAt`、`lastPage`、`resumePage`、`pageCount`、`zoteroAttachmentKey`、`sessionIds`、`presentationId`、`syncIdentityScope`、`syncRemoved`、`previousPaths`、`pendingSessionId`、`identityScope` |

`document` 行的 `scope` 实测可为空字符串；`key` 是稳定行键（长度可达 160 字符），不作为展示标题。`documentHash` 可与 `reader.sqlite3` 的 `reader_documents.hash` 关联，用同一份快照合并即可得到“文档标题 + 路径 + 作者 + 阅读进度”。

### 进度口径

- 当前页：优先 `resumePage`（大于 0 时），否则 `lastPage` / `furthestPage`。
- 总页数：`pageCount`。
- 百分比：有显式 `percent` / `progressPercent` 时优先；否则按 `当前页 / pageCount × 100` 计算并夹在 0–100。
- 最近阅读时间：`lastReadAt`，回退 `lastOpenedAt` / `updatedAt`。

## 3. 批注数据兼容层（非实测必需，版本差异）

实测的 `reader.sqlite3` 与 `reader-library.sqlite3` 均没有批注/高亮表，`library_rows` 也没有批注类行。因此当前版本仅能稳定导出文档清单、元数据与阅读进度。脚本为后续版本或其它环境预留了兼容读取：

1. **`library_rows` 批注类 `kind`**（大小写不敏感）：
   `annotation(s)`、`highlight(s)`、`note(s)`、`markup(s)`、`reader_annotation(s)`、`reader_highlight(s)`、`reader_note(s)`、`pdf_annotation(s)`、`margin_note(s)`、`comment(s)`。
   - `payload` 可以是单条批注对象，或含 `annotations` / `highlights` / `items` / `notes` / `marks` 列表的对象。
   - 文档关联字段候选：`documentHash`、`document_hash`、`docHash`、`fileHash`、`localFileId`、`documentId`、`docId`，或嵌套在 `document` 对象中。
2. **显式批注表**：表名命中 `annot|highlight|note|comment|markup|reader_marks?|^marks?$` 的表（排除已知元数据表）。
   - 列名按规范化同义词匹配，例如：
     - 文档：`document_hash` / `doc_hash` / `hash` / `document_id` / `file_hash` / `local_file_id` 等；
     - 页码：`page` / `page_number` / `pageIndex` / `pdf_page` 等；
     - 颜色：`color` / `colour` / `highlight_color` / `color_name` / `style` 等；
     - 选中文字：`selected_text` / `selectedText` / `highlighted_text` / `quote` / `selection` / `snippet` / `text` / `content`；
     - 备注：`note` / `notes` / `comment` / `remark` / `memo` / `annotation_text` / `body` / `content`；
     - 时间：`created_at` / `createdAt` / `created` / `timestamp` / `time` / `date`、`updated_at` / `modified_at` 等；
     - 其它：`id` / `uuid`、`type` / `annotation_type` / `kind`、`position` / `rects` / `bounds`、`document_title`、`file_name`。
   - 缺页码/颜色/时间/备注列不会导致失败；仅当缺少全部内容列（页码/颜色/文字/备注）时跳过该表。
   - 页/选中文字/备注均为空的记录跳过并计入 `skipped_rows`。

## 4. 不在 SQLite 内的阅读器状态（仅供排障）

- WebView2 LocalStorage 中存在 `scix-reader-sync-sb-cloud-v2/v3` 同步缓存，含 `progress.percent`、`resumePage`、`furthestPage`、`pageCount`、`lastReadAt`，以及文档元数据副本；它不在 SQLite 中，本 Skill 不读取。
- WebView2 IndexedDB（`http_tauri.localhost_0.indexeddb.leveldb`）实测包含解析块缓存与界面状态，未发现带 `color`/`rect` 字段的批注对象。
- `reader-v3` 目录的 `content/<hash>/parsed/*.json`、`overviews/` 等为解析缓存，不是批注存储。
- 若未来客户端版本把批注落到新的 SQLite 表或 `library_rows` 行，优先核对 `PRAGMA user_version` 与 `sqlite_master` 表名/列名后再运行导出。
