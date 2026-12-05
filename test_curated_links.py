import hashlib, json, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path

from database_migrations import migrate
from database_backup import backup_database
from import_commentaries import init_db
from rebuild_scripture_refs import rebuild

ANCHOR = "I was reading Psalm lxxxi. and was struck"


class CuratedLinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = self.root / "book.txt"
        self.book.write_text(ANCHOR)
        self.db = sqlite3.connect(self.root / "index.sqlite"); self.addCleanup(self.db.close)
        init_db(self.db); migrate(self.db)
        now = "2026-01-01"
        self.db.execute("INSERT INTO documents(id,rel_path,title,source_type,indexed_at) VALUES(1,?,?,?,?)",
                        (str(self.book), "Answers", "reference", now))
        self.db.execute("INSERT INTO documents(id,rel_path,title,source_type,indexed_at) VALUES(2,'p.txt','Play','blog',?)", (now,))
        self.db.execute("INSERT INTO chunks(id,document_id,chunk_index,content) VALUES(10,1,0,?)", (ANCHOR,))
        self.db.execute("INSERT INTO chunks(id,document_id,chunk_index,content) VALUES(20,2,0,'Act 2, scene 7 and Romans 8:28')")
        # what the old parser stored, wrongly, plus a good one and the hand-made link
        self.db.executemany("INSERT INTO chunk_refs(chunk_id,scripture_ref) VALUES(?,?)",
                            [(20, "Acts 2"), (20, "Romans 8:28"), (10, "Psalms 81:10")])
        self.db.commit()
        self.registry = {"works": [{"local_path": str(self.book), "sha256": hashlib.sha256(self.book.read_bytes()).hexdigest(),
                                    "passages": [{"reference": "Psalms 81:10", "anchor": "reading Psalm lxxxi."}]}]}

    def refs(self):
        return sorted(self.db.execute("SELECT chunk_id,scripture_ref,source FROM chunk_refs"))

    def test_rebuild_removes_false_links_but_keeps_curated(self):
        summary = rebuild(self.db, self.registry)
        self.assertEqual(self.refs(), [(10, "Psalms 81:10", "curated"), (20, "Romans 8:28", "parser")])
        self.assertEqual(summary["curated_links_checked"], 1)

    def test_rebuild_is_repeatable(self):
        rebuild(self.db, self.registry); first = self.refs()
        rebuild(self.db, self.registry)
        self.assertEqual(self.refs(), first)

    def test_missing_curated_link_is_restored_not_lost(self):
        self.db.execute("DELETE FROM chunk_refs WHERE chunk_id=10"); self.db.commit()
        rebuild(self.db, self.registry)
        self.assertIn((10, "Psalms 81:10", "curated"), self.refs())

    def test_changed_edition_stops_rebuild_and_changes_nothing(self):
        before = self.refs()
        self.registry["works"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            rebuild(self.db, self.registry)
        self.assertEqual(self.refs(), before)

    def test_ambiguous_anchor_stops_rebuild(self):
        self.db.execute("INSERT INTO chunks(id,document_id,chunk_index,content) VALUES(11,1,1,?)", (ANCHOR,)); self.db.commit()
        before = self.refs()
        with self.assertRaises(ValueError):
            rebuild(self.db, self.registry)
        self.assertEqual(self.refs(), before)

    def test_text_and_search_data_are_untouched(self):
        texts = self.db.execute("SELECT id,content FROM chunks ORDER BY id").fetchall()
        rebuild(self.db, self.registry)
        self.assertEqual(self.db.execute("SELECT id,content FROM chunks ORDER BY id").fetchall(), texts)


class MaintenanceBackupTests(unittest.TestCase):
    def test_maintenance_backup_is_new_and_not_the_reused_daily_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "s.sqlite"
            with closing(sqlite3.connect(source)) as db:
                db.execute("CREATE TABLE t(x)"); db.commit()
            daily = backup_database(source, root / "b")
            first = backup_database(source, root / "b", unique_label="pre-reference-rebuild")
            second = backup_database(source, root / "b", unique_label="pre-reference-rebuild")
            self.assertEqual(len({daily, first, second}), 3)
            self.assertEqual(backup_database(source, root / "b"), daily)


if __name__ == "__main__":
    unittest.main()
