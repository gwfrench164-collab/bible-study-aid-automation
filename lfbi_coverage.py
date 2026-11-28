"""Read-only reconciliation of LFBI resource manifests against files and index."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3


def audit(raw, processed, library, database, course_root=None):
    library = Path(library).resolve()
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        indexed = {str((library / path).resolve()): count for path, count in conn.execute(
            'SELECT d.rel_path, count(c.id) FROM documents d LEFT JOIN chunks c '
            'ON c.document_id=d.id GROUP BY d.id')}
    records = {}
    for key in ('downloaded_resources', 'already_available_resources'):
        for item in processed.get(key, []):
            records.setdefault(item.get('url'), []).append(item)
    transcripts = []
    if course_root is not None:
        for path in sorted(Path(course_root).glob('Week_*/transcripts/*.txt')):
            path = path.resolve()
            try:
                size = path.stat().st_size
                count = indexed.get(str(path), 0)
                transcripts.append({'path': str(path), 'size': size, 'indexed_chunks': count,
                                    'status': 'empty' if not size else ('indexed' if count else 'not_indexed'),
                                    'video_link': 'not_verified'})
            except OSError as error:
                transcripts.append({'path': str(path), 'status': 'unreadable', 'error': str(error)})
    resources, hashes = [], {}
    for resource in raw.get('resources', []):
        candidates = []
        for item in records.get(resource.get('url'), []):
            value = item.get('path') or item.get('existing_path')
            if not value:
                continue
            path = (library / value).resolve()
            state = {'path': str(path), 'status': 'missing', 'indexed_chunks': indexed.get(str(path), 0)}
            try:
                if path.is_file():
                    state['size'] = path.stat().st_size
                    state['status'] = 'empty' if not state['size'] else ('indexed' if state['indexed_chunks'] else 'not_indexed')
                    if state['size']:
                        digest = hashlib.sha256()
                        with path.open('rb') as stream:
                            for block in iter(lambda: stream.read(1024 * 1024), b''):
                                digest.update(block)
                        state['sha256'] = digest.hexdigest()
                        hashes.setdefault(digest.hexdigest(), set()).add(str(path))
            except OSError as error:
                state.update(status='unreadable', error=str(error))
            candidates.append(state)
        resources.append({'title': resource.get('title'), 'url': resource.get('url'),
                          'verified_indexed': any(c['status'] == 'indexed' for c in candidates), 'files': candidates})
    return {'local_transcripts': transcripts,
            'verified_indexed_transcripts': sum(t['status'] == 'indexed' for t in transcripts),
            'resource_count': len(resources),
            'verified_indexed_resources': sum(r['verified_indexed'] for r in resources),
            'resources': resources,
            'exact_duplicate_files': [sorted(paths) for paths in hashes.values() if len(paths) > 1],
            'videos': [{'url': url, 'status': 'transcript_coverage_not_verified'} for url in raw.get('youtube_links', [])],
            'scope': 'Resource presence and indexed chunks only; video transcripts and lesson-page completeness require separate verification. No files or database modified.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('raw', type=Path)
    parser.add_argument('processed', type=Path)
    parser.add_argument('--library', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--database', type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(json.loads(args.raw.read_text()), json.loads(args.processed.read_text()),
                           args.library, args.database or args.library / '99_Index/bible_study.db', args.processed.parent), indent=2))
