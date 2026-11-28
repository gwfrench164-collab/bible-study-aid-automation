import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from lfbi_coverage import audit


class CoverageTests(unittest.TestCase):
    def test_actual_presence_index_and_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / 'index.sqlite'
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript('CREATE TABLE documents(id INTEGER, rel_path TEXT); CREATE TABLE chunks(id INTEGER, document_id INTEGER);')
                conn.execute('INSERT INTO documents VALUES (1, ?)', ('a.txt',))
                conn.execute('INSERT INTO chunks VALUES (1, 1)')
                conn.commit()
            for name in ('a.txt', 'b.txt'):
                (root / name).write_text('same original material')
            (root / 'empty.txt').touch()
            names = ['a.txt', 'b.txt', 'empty.txt', 'missing.txt']
            raw = {'resources': [{'url': name} for name in names + ['untracked']], 'youtube_links': ['video']}
            processed = {'downloaded_resources': [{'url': name, 'path': str(root / name)} for name in names]}
            before = db.read_bytes()
            result = audit(raw, processed, root, db)
            self.assertEqual(result['verified_indexed_resources'], 1)
            self.assertEqual([r['files'][0]['status'] for r in result['resources'][:4]], ['indexed', 'not_indexed', 'empty', 'missing'])
            self.assertEqual(len(result['exact_duplicate_files']), 1)
            self.assertEqual(result['videos'][0]['status'], 'transcript_coverage_not_verified')
            self.assertEqual(db.read_bytes(), before)
