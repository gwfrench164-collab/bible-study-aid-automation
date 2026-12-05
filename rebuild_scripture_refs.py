"""Rebuild only parser-derived reference rows from stored text, under the updater lock.

Hand-verified (curated) links are never deleted: they are re-checked from web_discovery/registry.json
before and after, and the rebuild is rolled back if any is missing. Run without --apply to preview.
"""
from contextlib import closing
from pathlib import Path
import argparse, fcntl, json, sqlite3
from library_settings import INDEX_PATH
from database_backup import backup_database
from database_migrations import migrate
from curated_links import expected_links, apply_links, missing_links
from scripture_references import extract_references

REGISTRY = Path(__file__).resolve().parent / 'web_discovery' / 'registry.json'
BACKUPS = Path.home() / 'Library/Application Support/Bible Study Aid/backups'


def rebuild(conn, registry):
    """Replace parser rows with a fresh parse. Returns a summary dict. Raises (and rolls back) on any problem."""
    if conn.in_transaction:
        conn.commit()
    migrate(conn)
    links = expected_links(conn, registry)
    with conn:
        added, marked = apply_links(conn, links)
        before = conn.execute("SELECT count(*) FROM chunk_refs WHERE source='parser'").fetchone()[0]
        conn.execute("DELETE FROM chunk_refs WHERE source='parser'")
        written = 0
        for key, text in conn.execute('SELECT id,content FROM chunks').fetchall():
            for ref in extract_references(text):
                conn.execute("INSERT INTO chunk_refs(chunk_id,scripture_ref,source) SELECT ?,?,'parser' "
                             "WHERE NOT EXISTS (SELECT 1 FROM chunk_refs WHERE chunk_id=? AND scripture_ref=?)",
                             (key, ref, key, ref))
                written += conn.execute('SELECT changes()').fetchone()[0]
        lost = missing_links(conn, links)
        if lost:
            raise RuntimeError(f'Rebuild would lose curated links; rolled back: {lost}')
    return {'curated_links_checked': len(links), 'curated_added': added, 'curated_marked': marked,
            'parser_rows_before': before, 'parser_rows_after': written}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--database', type=Path, default=INDEX_PATH)
    parser.add_argument('--registry', type=Path, default=REGISTRY)
    args = parser.parse_args()
    if not args.apply:
        parser.exit(message='Preview only. Use --apply to rebuild parser-derived references after a fresh backup. '
                            'Original texts and curated links are not removed.\n')
    registry = json.loads(args.registry.read_text())
    lock = Path.home() / 'Library/Caches/BibleStudyAid/update.flock'
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a+') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, 'Updater is active; try again after it finishes.\n')
        print('Fresh pre-change backup:', backup_database(args.database, BACKUPS, unique_label='pre-reference-rebuild'), flush=True)
        with closing(sqlite3.connect(args.database)) as conn:
            conn.execute('PRAGMA busy_timeout=30000')
            print('Result:', rebuild(conn, registry), flush=True)
