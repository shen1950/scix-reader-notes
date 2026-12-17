# reader_notes.py

从玻尔桌面阅读器 SQLite 库导出高亮/批注与阅读进度为 Markdown 的主 CLI。

```bash
py -3 reader_notes.py --db <快照>/reader.sqlite3 --db <快照>/reader-library.sqlite3 --out-dir <输出目录>
py -3 reader_notes.py --help
```

- 仅使用 Python 标准库。
- 数据库只用只读 URI 打开，并执行 `PRAGMA query_only=ON`；建议传入复制后的快照。
- 支持 `--since`、`--limit`、`--doc`、`--json`；详细格式与退出码见项目根 `SKILL.md` 与 `README.md`。
- 不访问网络，不修改源数据库。
