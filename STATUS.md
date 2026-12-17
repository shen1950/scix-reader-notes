# STATUS — scix-reader-notes

## 目标

开发并发布「玻尔阅读器批注导出」Skill（云端规范名 `scix-reader-notes`）：从玻尔桌面客户端阅读器 SQLite 库只读提取 PDF 高亮、批注与阅读进度，导出为每文档一个 Markdown 加 `index.md`。

## 当前状态

已完成（2026-12-18）：

- **Schema 探测**（基于快照只读，未输出真实内容）：
  - 桌面端 `0.11.11`，windows 安装目录 `D:\Artificial_Intelligence\玻尔·科学空间`。
  - `reader.sqlite3`（`user_version=4`）：`reader_workspaces`、`reader_roots`、`reader_documents`、`reader_files`、`reader_resource_handles`、`reader_pdf_translation_tasks`、`reader_parse_tasks`。没有批注表与阅读进度列。
  - `reader-library.sqlite3`（`user_version=1`）：`library_rows(kind, scope, key, payload)`，实测 `kind` 仅 `account` / `binding` / `document`；`document` 含标题、作者、页数、`resumePage` / `lastPage` / `lastReadAt` 等进度信息。**实测库中没有批注表或批注行。**
  - 另查 WebView IndexedDB/LocalStorage：只见阅读进度同步缓存与解析块，不是 SQLite 批注数据。详见 `references/schema-notes.md`。
- **CLI**：`scripts/reader_notes.py`，仅标准库；支持 `--db`（可重复/自动发现）、`--out-dir`、`--since`、`--limit`、`--doc`、`--json`；只读 URI + `PRAGMA query_only=ON`；每文档一个 Markdown + `index.md`；按页排序，含颜色/选中文字/备注/时间/位置；无批注/空库/缺表/缺列/异常 JSON 均有友好提示与退出码；兼容 `library_rows` 批注类行和显式批注表。
- **测试**：`tests/test_reader_notes.py` 12 项，合成 fixture（中文、多色、多文档、空库、缺列、异常值、自动发现合并、重复标题、过滤参数）全部通过。
- **真实快照冒烟**：退出码 0；10 个文档、0 条批注、0 跳过行、0 无效 JSON；原库与快照 sha256 一致（原库未被写入）；真实导出只在 `_scratch/real-export/`（已 gitignore）。统计见 `output/verification-summary.json`。
- **Lint**：`skill_lint.py` 退出码 0，error 0 / warn 2 / info 1；warn 为 `CLOUD003` 对 `_scratch/` 与 `output/` 目录的提醒（工作区规定目录，上云包已排除）。
- **本地安装**：`C:\Users\LENOVO\.bohrium\skills\scix-reader-notes\`（仅 `SKILL.md`、`scripts/reader_notes.py`、`scripts/README.md`、`references/schema-notes.md`；4 文件读回 sha256 与项目副本完全一致）。`.bohrium` 是 C 盘真实目录而非 Junction（已按规则确认，不重建不清理）。
- **GitHub**：公开仓库 `https://github.com/shen1950/scix-reader-notes` 已创建并推送 `main`（初始提交 `51af34b`，远端 `refs/heads/main` 校验一致；仓库 `private=false`，`default_branch=main`）。
- **玻尔云端发布**：ZIP 链路全部成功。
  - staging id：`a3946a4b-eac8-4e5e-8191-fa6fc9b93ce0`
  - skill id：`2581`，状态 `drafted` → 已发布 `1.0.0`
  - 发布版本 id：`skillver_kkkftRxDlEUM0uIJEGWdIToV`
  - checksum：`sha256-v1:be2ab3cf05eb0173a5d57c55c55756d45be668d9220e8ffd7fcb52adfd973c42`
  - publish-check：`publishable=true`，5 项检查 passed
  - visibility：private 成功 → public 请求成功；公开后 `bohr skills search --query scix-reader-notes` 可搜到（total 1）
  - 回执见 `output/cloud-publish-receipt.json`。

## 验证记录

```text
py -3 -m unittest discover -s tests -v
Ran 12 tests — OK

py -3 scripts/reader_notes.py --db _scratch/db-snapshot/reader-v3.sqlite3 \
  --db _scratch/db-snapshot/reader-library.sqlite3 --out-dir _scratch/real-export --json
EXIT=0; documents=10; documents_with_annotations=0; annotations=0; skipped_rows=0; invalid_json_rows=0

py -3 ../scix-skill-lint/scripts/skill_lint.py .
LINT_EXIT=0; error 0 / warn 2 / info 1

py -3 tools/workspace-hygiene/wsweep.py sweep --project projects/01-agent-tooling/scix-reader-notes --apply
py -3 tools/workspace-hygiene/wsweep.py check --project projects/01-agent-tooling/scix-reader-notes
CHECK_EXIT=0
```

- wsweep 首次把根目录 `SKILL.md` 收进 `output/`；已移回并在 `.wsproject` 的 `keep_in_root` 登记 `SKILL.md`、`LICENSE`，重跑后门禁通过。
- 本地安装读回 sha256：
  - `SKILL.md`：`1a971f2042b7990a89c048714b2443b17a703d14b742361dde68948e6ed95d9c`
  - `scripts/reader_notes.py`：`f947f72126739dfd3bf703c25b4840acaa0e372c3066133989cdfac5fd43b4d8`
  - `scripts/README.md`：`2dcc854fdfd643e1bd8674735404e0df251b96efafc518183642c32921d688cf`
  - `references/schema-notes.md`：`9b9c6a4914941226232b04a6307a1d1bb46743e3f76fa0388eb633bcb228f6bb`

## 限制 / 已知坑

- 当前客户端 `0.11.11` 的 SQLite 不保存批注：真实库只能导出文档清单、元数据与阅读进度（0 条批注并给出提示）。如果能确认这批真实高亮在别处（例如未来版本的新表或 WebView 状态），需按新 schema 扩展并重新实测。
- 现有批注表/批注行兼容逻辑用合成 fixture 验证，尚未在真实的带批注数据库上验过。
- 数据库结构可能随客户端版本变化；缺列/异常行会跳过并计数，不会中断。
- 页码按库中存储原样使用，不做 0/1 基准转换；时间统一为 UTC；WebView LocalStorage 百分比不读取。

## 待用户事项

1. **云端可见性**：`visibility public` 已返回成功且搜索可见，但 `bohr skills detail` 中 `scixVisible=false`、`certified=false`；如网页端展示/审核开关未自动变化，需要用户登录玻尔网页端确认或提交展示审核。
2. **新会话发现**：本地 Skill 已安装到 `~/.bohrium/skills/scix-reader-notes`，通常在下一个新对话轮次才会被客户端发现/加载；本轮未声称已在运行时加载。
3. **真实批注来源确认**：若用户认为阅读器里已有高亮/批注，请确认它们是否在云同步或其它位置；当前本地 SQLite 快照内为 0 条。
