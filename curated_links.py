"""Hand-verified Scripture links (from web_discovery/registry.json) that the text parser cannot reproduce.

These rows are marked source='curated' in chunk_refs so that a reference rebuild, which only
re-creates what the parser finds in the text, never deletes them.
"""
import hashlib
from pathlib import Path


def expected_links(db, data):
    """Return [(chunk_id, reference)] for every curated passage in the registry.

    Raises ValueError when the source file changed or an anchor no longer matches exactly one chunk,
    because silently guessing would attach a link to the wrong passage.
    """
    links = []
    for work in data.get("works", []):
        if not work.get("passages"):
            continue
        source = Path(work["local_path"])
        if hashlib.sha256(source.read_bytes()).hexdigest() != work["sha256"]:
            raise ValueError(f"Edition changed: {source}")
        chunks = db.execute(
            "SELECT c.id,c.content FROM chunks c JOIN documents d ON c.document_id=d.id WHERE d.rel_path=?",
            (str(source),)).fetchall()
        for passage in work["passages"]:
            ids = [i for i, text in chunks if passage["anchor"] in " ".join(text.split())]
            if len(ids) != 1:
                raise ValueError(f"Recheck indexed passage: {passage['anchor']}")
            links.append((ids[0], passage["reference"]))
    return links


def apply_links(db, links):
    """Insert missing curated links and mark existing identical ones as curated. Returns (added, marked)."""
    added = marked = 0
    for chunk_id, reference in links:
        found = db.execute("SELECT id,source FROM chunk_refs WHERE chunk_id=? AND scripture_ref=?",
                           (chunk_id, reference)).fetchall()
        if not found:
            db.execute("INSERT INTO chunk_refs(chunk_id,scripture_ref,source) VALUES(?,?,'curated')",
                       (chunk_id, reference))
            added += 1
        elif any(source != "curated" for _, source in found):
            db.execute("UPDATE chunk_refs SET source='curated' WHERE chunk_id=? AND scripture_ref=?",
                       (chunk_id, reference))
            marked += 1
    return added, marked


def missing_links(db, links):
    return [(c, r) for c, r in links if not db.execute(
        "SELECT 1 FROM chunk_refs WHERE chunk_id=? AND scripture_ref=? AND source='curated'", (c, r)).fetchone()]
