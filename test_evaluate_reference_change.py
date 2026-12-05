import csv, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from argparse import Namespace

import evaluate_reference_change as ev
from import_commentaries import init_db


class EvaluationToolTests(unittest.TestCase):
    def test_report_lists_removed_and_added_and_never_writes_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db_path = root / "i.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                init_db(db)
                db.execute("INSERT INTO documents(id,rel_path,title,source_type,indexed_at) VALUES(1,'a','Play','blog','x')")
                db.execute("INSERT INTO chunks(id,document_id,chunk_index,content) VALUES(1,1,0,"
                           "'Act 2, scene 7. See Re 12:9 and John 3:16, 18.')")
                db.executemany("INSERT INTO chunk_refs(chunk_id,scripture_ref) VALUES(1,?)",
                               [("Acts 2",), ("Revelation 12:9",), ("John 3:16",)])
                db.commit()
            before = db_path.read_bytes()
            ev.report(Namespace(database=str(db_path), out=str(root / "out"), registry=None, seed=1))
            self.assertEqual(db_path.read_bytes(), before)
            removed = list(csv.DictReader(open(root / "out/removed.csv", encoding="utf-8")))
            added = list(csv.DictReader(open(root / "out/added.csv", encoding="utf-8")))
            self.assertEqual([r["reference"] for r in removed], ["Acts 2"])
            self.assertIn("Act 2, scene 7", removed[0]["context"])
            self.assertEqual([r["reference"] for r in added], ["John 3:18"])
            self.assertTrue((root / "out/summary.md").exists())


if __name__ == "__main__":
    unittest.main()
