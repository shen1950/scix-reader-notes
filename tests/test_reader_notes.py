#!/usr/bin/env python3
"""Unit tests for scix-reader-notes using synthetic fixtures only."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import reader_notes as rn  # noqa: E402


def run_main(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = rn.main(argv)
        except SystemExit as exc:
            code = int(exc.code) if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doc_payload(
    doc_hash: str,
    title: str,
    authors,
    file_name: str = "论文.pdf",
    page_count: int = 10,
    resume_page: int = 5,
    last_read: str = "2026-12-10T08:00:00Z",
    added: str = "2026-12-01T08:00:00Z",
):
    return {
        "absolutePath": r"C:\fixture" + "\\" + file_name,
        "abstract": "",
        "addedAt": added,
        "authors": authors,
        "displayTitle": title,
        "displayTitleCustom": False,
        "documentHash": doc_hash,
        "fileName": file_name,
        "lastOpenedAt": last_read,
        "lastPage": resume_page,
        "lastReadAt": last_read,
        "pageCount": page_count,
        "resumePage": resume_page,
        "title": title,
    }


def ann_payload(doc_hash: str, **kwargs):
    base = {"documentHash": doc_hash}
    base.update(kwargs)
    return base


def create_library_db(path: Path, rows):
    con = sqlite3.connect(path)
    con.execute(
        """
        CREATE TABLE library_rows (
            kind TEXT NOT NULL, scope TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY (kind, scope, key)
        )
        """
    )
    for kind, scope, key, payload in rows:
        if not isinstance(payload, str):
            payload = json.dumps(payload, ensure_ascii=False)
        con.execute(
            "INSERT INTO library_rows(kind, scope, key, payload) VALUES (?, ?, ?, ?)",
            (kind, scope, key, payload),
        )
    con.commit()
    con.close()


def create_reader_v3_tables(con: sqlite3.Connection):
    con.executescript(
        """
        CREATE TABLE reader_documents (
          hash TEXT PRIMARY KEY NOT NULL,
          parse_status TEXT NOT NULL,
          parser_recipe TEXT NOT NULL,
          revision TEXT,
          title TEXT,
          error_code TEXT,
          error_json TEXT
        );
        CREATE TABLE reader_files (
          root_id INTEGER NOT NULL,
          relative_path TEXT NOT NULL,
          hash TEXT NOT NULL,
          source_size_bytes INTEGER NOT NULL DEFAULT -1,
          source_mtime_ns INTEGER NOT NULL DEFAULT -1,
          PRIMARY KEY(root_id, relative_path)
        );
        CREATE TABLE reader_parse_tasks (
          document_hash TEXT PRIMARY KEY NOT NULL,
          parser_recipe TEXT NOT NULL,
          state TEXT NOT NULL,
          reason TEXT NOT NULL,
          priority TEXT NOT NULL,
          attempt_count INTEGER NOT NULL DEFAULT 0,
          next_attempt_at_ms INTEGER,
          last_error_code TEXT,
          lease_id TEXT,
          updated_at_ms INTEGER NOT NULL
        );
        CREATE TABLE reader_pdf_translation_tasks (
          document_hash TEXT NOT NULL,
          source_revision TEXT NOT NULL,
          profile_key TEXT NOT NULL,
          target_language TEXT NOT NULL,
          page_contract TEXT NOT NULL,
          token TEXT NOT NULL,
          status TEXT NOT NULL,
          output_json TEXT,
          updated_at INTEGER NOT NULL,
          PRIMARY KEY(document_hash, source_revision, profile_key, target_language, page_contract)
        );
        CREATE TABLE reader_resource_handles (
          resource_id TEXT PRIMARY KEY NOT NULL,
          kind TEXT NOT NULL,
          identity_key TEXT NOT NULL UNIQUE,
          document_hash TEXT NOT NULL,
          revision TEXT NOT NULL,
          chunk_recipe_key TEXT NOT NULL,
          block_id TEXT NOT NULL,
          chunk_content_key TEXT NOT NULL
        );
        CREATE TABLE reader_roots (
          root_id INTEGER PRIMARY KEY AUTOINCREMENT,
          workspace_id TEXT NOT NULL,
          root_identity_key TEXT NOT NULL,
          native_locator TEXT NOT NULL,
          display_path TEXT NOT NULL,
          UNIQUE(workspace_id, root_identity_key)
        );
        CREATE TABLE reader_workspaces (
          workspace_id TEXT PRIMARY KEY NOT NULL
        );
        """
    )


def create_reader_v3_db(path: Path, docs, files=None, with_annotations=False):
    con = sqlite3.connect(path)
    create_reader_v3_tables(con)
    con.execute("INSERT INTO reader_workspaces(workspace_id) VALUES ('ws-1')")
    con.execute(
        "INSERT INTO reader_roots(workspace_id, root_identity_key, native_locator, display_path) VALUES ('ws-1', 'root-key', '/fixture', '/fixture')"
    )
    root_id = con.execute("SELECT root_id FROM reader_roots LIMIT 1").fetchone()[0]
    for title, doc_hash, parse_status in docs:
        con.execute(
            "INSERT INTO reader_documents(hash, parse_status, parser_recipe, revision, title) VALUES (?, ?, 'rust-v1', 'r1', ?)",
            (doc_hash, parse_status, title),
        )
    for rel_path, doc_hash in (files or []):
        con.execute(
            "INSERT INTO reader_files(root_id, relative_path, hash, source_size_bytes, source_mtime_ns) VALUES (?, ?, ?, 100, 1)",
            (root_id, rel_path, doc_hash),
        )
    if with_annotations:
        con.execute(
            """
            CREATE TABLE reader_annotations (
              id TEXT PRIMARY KEY,
              document_hash TEXT,
              page TEXT,
              color TEXT,
              selected_text TEXT,
              created_at TEXT
            )
            """
        )
    con.commit()
    con.close()


def write_rows(path: Path, rows):
    con = sqlite3.connect(path)
    con.executemany("INSERT INTO reader_annotations VALUES (?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()


class ReaderNotesCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.out = self.base / "out"
        self.hash1 = "a" * 64
        self.hash2 = "b" * 64
        self.hash3 = "c" * 64

    def tearDown(self):
        self.tmp.cleanup()

    def make_multi_library(self) -> Path:
        db = self.base / "reader-library.sqlite3"
        ts_ms = int(datetime(2026, 12, 10, 8, 3, tzinfo=timezone.utc).timestamp() * 1000)
        rows = [
            ("account", "acct", "", json.dumps({"deviceRemovedLocalFileIds": []})),
            ("binding", "acct", "binding-1", json.dumps({"localFileId": "lf-1", "sessionIds": []})),
            ("document", "", "doc-key-1", doc_payload(self.hash1, "中文测试论文：多色批注", ["张三", "李四"], "测试论文.pdf", 10, 5)),
            ("document", "", "doc-key-2", doc_payload(self.hash2, "暂无批注的文档", ["王五"], "空批注.pdf", 4, 2, "2026-12-09T08:00:00Z")),
            (
                "annotation",
                "",
                "ann-1",
                ann_payload(
                    self.hash1,
                    page=3,
                    color="yellow",
                    text="第三页的中文高亮",
                    note="这里要复习",
                    createdAt="2026-12-10T08:01:00Z",
                    updatedAt="2026-12-11T09:00:00Z",
                    type="highlight",
                ),
            ),
            (
                "annotation",
                "",
                "ann-2",
                ann_payload(
                    self.hash1,
                    page=1,
                    color="blue",
                    selectedText="第一页的高亮",
                    note="",
                    createdAt="2026-12-10T08:02:00Z",
                    type="underline",
                ),
            ),
            (
                "annotation",
                "",
                "ann-3",
                ann_payload(
                    self.hash1,
                    page=3,
                    color="#b8e986",
                    text="第三页第二段",
                    note="绿色备注",
                    createdAt=ts_ms,
                ),
            ),
            (
                "annotation",
                "",
                "ann-4",
                ann_payload(
                    self.hash1,
                    page="2",
                    color={"name": "红色", "hex": "#ffb3ba"},
                    selectedText="第二页字符串页码",
                    comment="字典颜色",
                    timestamp="2026-12-10 08:04:00",
                ),
            ),
            ("annotation", "", "broken-json", "{not valid json"),
        ]
        create_library_db(db, rows)
        return db

    def test_library_export_multi_doc_multi_color_sorted_by_page(self):
        db = self.make_multi_library()
        before = file_sha256(db)
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out)])
        self.assertEqual(code, 0, err)
        self.assertEqual(file_sha256(db), before)
        self.assertIn("已导出 2 个文档", out)
        self.assertIn("共 4 条批注", out)
        self.assertNotIn("第三页的中文高亮", out)
        self.assertNotIn("中文测试论文", out)
        self.assertIn("payload 不是有效 JSON", out)

        index = (self.out / "index.md").read_text(encoding="utf-8")
        self.assertIn("- 文档数：2", index)
        self.assertIn("- 有批注文档数：1", index)
        self.assertIn("- 批注总数：4", index)
        self.assertIn("中文测试论文：多色批注", index)
        self.assertIn("50%（第 5 / 10 页）", index)
        self.assertIn("暂无批注的文档", index)

        md_files = [p for p in self.out.glob("*.md") if p.name != "index.md"]
        self.assertEqual(len(md_files), 2)
        main_md = next(p.read_text(encoding="utf-8") for p in md_files if "中文测试论文" in p.name)
        empty_md = next(p.read_text(encoding="utf-8") for p in md_files if "暂无批注的文档" in p.name)

        self.assertIn("- 作者：张三、李四", main_md)
        self.assertIn("- 阅读进度：50%（第 5 / 10 页）", main_md)
        self.assertIn("- 批注数量：4", main_md)
        self.assertIn("黄色（#ffd400）", main_md)
        self.assertIn("蓝色（#a8d8ff）", main_md)
        self.assertIn("绿色（#b8e986）", main_md)
        self.assertIn("红色（#ffb3ba）", main_md)
        self.assertIn("这里要复习", main_md)
        self.assertIn("2026-12-10 08:01:00 UTC", main_md)
        self.assertIn("2026-12-11 09:00:00 UTC", main_md)
        self.assertIn("2026-12-10 08:03:00 UTC", main_md)
        self.assertIn("第二页字符串页码", main_md)
        self.assertIn("类型：下划线", main_md)
        self.assertLess(main_md.index("### 第 1 页"), main_md.index("### 第 2 页"))
        self.assertLess(main_md.index("### 第 2 页"), main_md.index("### 第 3 页"))
        self.assertIn("该文档暂无高亮或批注。", empty_md)

    def test_json_summary_has_counts_and_no_content(self):
        db = self.make_multi_library()
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out), "--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["summary"]["documents"], 2)
        self.assertEqual(data["summary"]["documents_with_annotations"], 1)
        self.assertEqual(data["summary"]["annotations"], 4)
        self.assertEqual(data["summary"]["pages_with_annotations"], 3)
        self.assertEqual(data["summary"]["invalid_json_rows"], 1)
        self.assertNotIn("第三页的中文高亮", out)
        self.assertNotIn("中文测试论文", out)
        self.assertTrue(data["warnings"])

    def test_filters_since_limit_doc(self):
        db = self.base / "filters.sqlite3"
        rows = [
            ("document", "", "d1", doc_payload(self.hash1, "过滤文档甲", ["甲"], "a.pdf", 4, 2, "2026-12-01T00:00:00Z", "2026-11-01T00:00:00Z")),
            ("document", "", "d2", doc_payload(self.hash2, "过滤文档乙", ["乙"], "b.pdf", 5, 3, "2026-12-10T00:00:00Z", "2026-11-01T00:00:00Z")),
            ("document", "", "d3", doc_payload(self.hash3, "关键字丙", ["丙"], "c.pdf", 8, 4, "2026-12-08T00:00:00Z", "2026-11-01T00:00:00Z")),
            ("annotation", "", "a1", ann_payload(self.hash1, page=1, color="yellow", text="旧批注", note="旧", createdAt="2026-11-20T00:00:00Z")),
            ("annotation", "", "a2", ann_payload(self.hash1, page=2, color="blue", text="新批注", note="新", createdAt="2026-12-06T00:00:00Z")),
            ("annotation", "", "a3", ann_payload(self.hash2, page=1, color="green", text="乙批注", note="", createdAt="2026-12-09T00:00:00Z")),
        ]
        create_library_db(db, rows)

        out1 = self.base / "out_since"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out1), "--since", "2026-12-05"])
        self.assertEqual(code, 0, err)
        index1 = (out1 / "index.md").read_text(encoding="utf-8")
        self.assertIn("- 文档数：3", index1)
        self.assertIn("- 批注总数：2", index1)
        doc1_md = next(p.read_text(encoding="utf-8") for p in out1.glob("过滤文档甲*.md"))
        self.assertNotIn("旧批注", doc1_md)
        self.assertIn("新批注", doc1_md)

        out2 = self.base / "out_limit"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out2), "--limit", "1"])
        self.assertEqual(code, 0, err)
        index2 = (out2 / "index.md").read_text(encoding="utf-8")
        self.assertIn("- 文档数：1", index2)
        self.assertIn("过滤文档乙", index2)
        self.assertNotIn("过滤文档甲", index2)

        out3 = self.base / "out_doc"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out3), "--doc", "关键字"])
        self.assertEqual(code, 0, err)
        index3 = (out3 / "index.md").read_text(encoding="utf-8")
        self.assertIn("- 文档数：1", index3)
        self.assertIn("关键字丙", index3)

        out4 = self.base / "out_doc_author"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out4), "--doc", "乙"])
        self.assertEqual(code, 0, err)
        self.assertIn("过滤文档乙", (out4 / "index.md").read_text(encoding="utf-8"))

        out5 = self.base / "out_nomatch"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out5), "--doc", "不存在的关键字"])
        self.assertEqual(code, 3)
        self.assertIn("未找到可导出的文档或批注", out)
        self.assertIn("未找到可导出的文档或批注", (out5 / "index.md").read_text(encoding="utf-8"))

    def test_observed_reader_v3_schema_without_annotation_table(self):
        db = self.base / "reader.sqlite3"
        create_reader_v3_db(
            db,
            docs=[("Reader V3 文档标题", self.hash1, "ready")],
            files=[("folder/paper.pdf", self.hash1)],
            with_annotations=False,
        )
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out)])
        self.assertEqual(code, 0, err)
        self.assertIn("已导出 1 个文档", out)
        self.assertIn("未发现批注记录", out)
        index = (self.out / "index.md").read_text(encoding="utf-8")
        self.assertIn("Reader V3 文档标题", index)
        self.assertIn("批注总数：0", index)
        doc_md = next(self.out.glob("Reader*.md")).read_text(encoding="utf-8")
        self.assertIn("该文档暂无高亮或批注。", doc_md)

    def test_explicit_annotation_table_missing_columns_and_abnormal_values(self):
        db = self.base / "reader-with-ann.sqlite3"
        create_reader_v3_db(
            db,
            docs=[("带批注表的文档", self.hash1, "ready")],
            files=[("paper.pdf", self.hash1)],
            with_annotations=True,
        )
        write_rows(
            db,
            [
                ("ann-1", self.hash1, "2", "#ffd400", "表格里的中文选中", "2026-12-12T10:00:00Z"),
                ("ann-2", None, "abc", "unknown-color", "异常页码也可导出", "2026-12-12T11:00:00+08:00"),
                ("ann-3", self.hash1, "1", None, "无颜色无时间的批注", None),
                ("ann-4", self.hash1, "1", None, None, None),
            ],
        )
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out), "--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["documents"], 1)
        self.assertEqual(data["summary"]["annotations"], 3)
        self.assertEqual(data["summary"]["skipped_rows"], 1)
        md = next(self.out.glob("带批注表的文档*.md")).read_text(encoding="utf-8")
        self.assertIn("### 第 1 页", md)
        self.assertIn("### 第 2 页", md)
        self.assertIn("### 页码未知", md)
        self.assertIn("黄色（#ffd400）", md)
        self.assertIn("unknown-color", md)
        self.assertIn("未标注颜色", md)
        self.assertIn("无颜色无时间的批注", md)
        self.assertIn("- 备注：\n  > （无）", md)
        self.assertIn("2026-12-12 10:00:00 UTC", md)
        self.assertIn("2026-12-12 03:00:00 UTC", md)
        self.assertIn("- 时间：未知", md)

    def test_nested_annotation_list_and_duplicate_dedupe(self):
        db = self.base / "nested.sqlite3"
        rows = [
            ("document", "", "d1", doc_payload(self.hash1, "嵌套批注", ["作者"], "n.pdf", 2, 1)),
            (
                "highlights",
                "",
                "h1",
                {
                    "documentHash": self.hash1,
                    "highlights": [
                        {"page": 1, "color": "blue", "text": "嵌套文字一", "note": "嵌套备注", "createdAt": "2026-12-01T00:00:00Z"},
                        {"page": 1, "color": "blue", "text": "嵌套文字一", "note": "嵌套备注", "createdAt": "2026-12-01T00:00:00Z"},
                    ],
                },
            ),
        ]
        create_library_db(db, rows)
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out), "--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["annotations"], 1)

    def test_duplicate_titles_use_unique_filenames(self):
        db = self.base / "dups.sqlite3"
        rows = [
            ("document", "", "d1", doc_payload(self.hash1, "同名文档", ["甲"], "1.pdf", 2, 1)),
            ("document", "", "d2", doc_payload(self.hash2, "同名文档", ["乙"], "2.pdf", 2, 1)),
        ]
        create_library_db(db, rows)
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out)])
        self.assertEqual(code, 0, err)
        md_files = sorted(p.name for p in self.out.glob("同名文档-*.md"))
        self.assertEqual(len(md_files), 2)
        self.assertNotEqual(md_files[0], md_files[1])

    def test_empty_library_and_missing_columns(self):
        db = self.base / "empty.sqlite3"
        create_library_db(db, [])
        out_empty = self.base / "out_empty"
        code, out, err = run_main(["--db", str(db), "--out-dir", str(out_empty)])
        self.assertEqual(code, 3)
        self.assertIn("未找到可导出的文档或批注", out)
        self.assertTrue((out_empty / "index.md").exists())

        db2 = self.base / "missing-col.sqlite3"
        con = sqlite3.connect(db2)
        con.execute("CREATE TABLE library_rows (kind TEXT, key TEXT, payload TEXT)")
        con.commit()
        con.close()
        out_missing = self.base / "out_missing"
        code, out, err = run_main(["--db", str(db2), "--out-dir", str(out_missing)])
        self.assertEqual(code, 3)
        self.assertIn("缺少列", out)
        self.assertIn("scope", out)

    def test_missing_db_and_invalid_file(self):
        missing = self.base / "does-not-exist.sqlite3"
        code, out, err = run_main(["--db", str(missing), "--out-dir", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("数据库文件不存在", err)
        self.assertNotIn("Traceback", err)

        bad = self.base / "not-a-db.sqlite3"
        bad.write_text("this is not sqlite", encoding="utf-8")
        code, out, err = run_main(["--db", str(bad), "--out-dir", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("SQLite", err)
        self.assertNotIn("Traceback", err)

        empty_file = self.base / "zero-tables.sqlite3"
        sqlite3.connect(empty_file).close()
        code, out, err = run_main(["--db", str(empty_file), "--out-dir", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("没有数据表", err)

    def test_since_filters_annotations_without_timestamp(self):
        db = self.base / "no-time.sqlite3"
        rows = [
            ("document", "", "d1", doc_payload(self.hash1, "无时间批注", ["甲"], "a.pdf", 2, 1, "2026-12-10T00:00:00Z")),
            ("annotation", "", "a1", ann_payload(self.hash1, page=1, color="yellow", text="没有时间", note="")),
        ]
        create_library_db(db, rows)
        code, out, err = run_main(["--db", str(db), "--out-dir", str(self.out), "--since", "2026-12-01"])
        self.assertEqual(code, 0, err)
        self.assertIn("- 批注总数：0", (self.out / "index.md").read_text(encoding="utf-8"))

    def test_auto_discovery_and_merge_between_databases(self):
        home = self.base / "home"
        appdata = self.base / "appdata"
        v3_dir = home / ".bohrium" / "desktop" / "prod" / "reader-v3"
        lib_dir = appdata / "com.bohrium.scix"
        v3_dir.mkdir(parents=True)
        lib_dir.mkdir(parents=True)
        create_reader_v3_db(
            v3_dir / "reader.sqlite3",
            docs=[("合并文档", self.hash1, "ready")],
            files=[("folder/merged.pdf", self.hash1)],
        )
        create_library_db(
            lib_dir / "reader-library.sqlite3",
            [
                ("document", "", "d1", doc_payload(self.hash1, "合并文档（库）", ["作者甲", "作者乙"], "merged.pdf", 10, 5)),
                ("annotation", "", "a1", ann_payload(self.hash1, page=4, color="green", text="合并后的批注", note="来自库", createdAt="2026-12-10T00:00:00Z")),
            ],
        )
        env = os.environ.copy()
        env.update(
            {
                "USERPROFILE": str(home),
                "HOME": str(home),
                "APPDATA": str(appdata),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            }
        )
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "reader_notes.py"), "--out-dir", str(self.out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=str(self.base),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("已导出 1 个文档", proc.stdout)
        index = (self.out / "index.md").read_text(encoding="utf-8")
        self.assertIn("合并文档", index)
        self.assertIn("作者甲、作者乙", index)
        self.assertIn("50%（第 5 / 10 页）", index)
        md = next(self.out.glob("合并文档-*.md")).read_text(encoding="utf-8")
        self.assertIn("合并后的批注", md)
        self.assertIn("来自库", md)
        self.assertIn("folder", md.replace("\\", "/"))

    def test_help_entrypoint(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "reader_notes.py"), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(self.base),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--db", proc.stdout)
        self.assertIn("--out-dir", proc.stdout)
        self.assertIn("--since", proc.stdout)
        self.assertIn("--limit", proc.stdout)
        self.assertIn("--doc", proc.stdout)
        self.assertIn("--json", proc.stdout)


if __name__ == "__main__":
    unittest.main()
