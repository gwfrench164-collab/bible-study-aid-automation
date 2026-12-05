"""Read-only evaluation of a Scripture-reference change, for review BEFORE any rebuild.

report    Compare the references now stored in a database with what the current parser would store.
          Writes a summary and CSV files (added, removed, balanced sample, curated-link check).
searches  Run the same searches against two database copies (before / after) and compare.

Nothing here modifies a database or any source file. Point it at a COPY made by a verified backup/restore.
A lower reference count is not evidence of improvement: review the removed and added lists.
"""
import argparse, csv, json, random, re, sqlite3, sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from scripture_references import PATTERN, extract_references

DEFAULT_SEARCHES = ["Acts 15", "Romans 8:28", "John 3:16", "Psalms 81:10", "Nehemiah", "Romans 8:28-9:3",
                    "Revelation 12:9", "Exodus 15:22", "love"]
SAMPLE_PER_TYPE = 20
CONTEXT = 70


def context_for(text, reference):
    """Show the words around where a reference was (or would be) found."""
    for match in PATTERN.finditer(text):
        if reference in extract_references(match.group(), mode="query"):
            a, b = max(0, match.start() - CONTEXT), min(len(text), match.end() + CONTEXT)
            return " ".join(text[a:b].split())
    return " ".join(text[:2 * CONTEXT].split())


def open_readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def has_source_column(conn):
    return "source" in {r[1] for r in conn.execute("PRAGMA table_info(chunk_refs)")}


def compare(conn):
    stored = defaultdict(set)
    curated = defaultdict(set)
    column = has_source_column(conn)
    query = "SELECT chunk_id,scripture_ref," + ("source" if column else "'parser'") + " FROM chunk_refs"
    for chunk_id, ref, source in conn.execute(query):
        (curated if source == "curated" else stored)[chunk_id].add(ref)
    rows = []
    docs = {}
    for chunk_id, text, title, source_type in conn.execute(
            "SELECT c.id,c.content,d.title,d.source_type FROM chunks c JOIN documents d ON d.id=c.document_id"):
        new = set(extract_references(text))
        old = stored.get(chunk_id, set())
        docs[chunk_id] = (title, source_type)
        for ref in old - new:
            rows.append(("removed", chunk_id, source_type, title, ref, context_for(text, ref)))
        for ref in new - old:
            rows.append(("added", chunk_id, source_type, title, ref, context_for(text, ref)))
    return rows, stored, curated, docs


def curated_check(conn, registry_path):
    """Are the registry's hand-verified links present? (Read-only; uses the same matching rules as the rebuild.)"""
    from curated_links import expected_links
    try:
        links = expected_links(conn, json.loads(Path(registry_path).read_text()))
    except (OSError, ValueError) as error:
        return None, f"could not check: {error}"
    have = set(conn.execute("SELECT chunk_id,scripture_ref FROM chunk_refs"))
    return [(c, r, (c, r) in have) for c, r in links], None


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def report(args):
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    with closing(open_readonly(args.database)) as conn:
        rows, stored, curated, docs = compare(conn)
        total_old = sum(len(v) for v in stored.values())
        counts = Counter(r[0] for r in rows)
        by_type = defaultdict(Counter)
        for kind, _, source_type, *_ in rows:
            by_type[source_type][kind] += 1
        checked, problem = curated_check(conn, args.registry) if args.registry else (None, "no registry given")
    header = ["change", "chunk_id", "source_type", "title", "reference", "context"]
    write_csv(out / "removed.csv", header, [r for r in rows if r[0] == "removed"])
    write_csv(out / "added.csv", header, [r for r in rows if r[0] == "added"])
    rng = random.Random(args.seed)
    sample = []
    for kind in ("removed", "added"):
        grouped = defaultdict(list)
        for row in rows:
            if row[0] == kind:
                grouped[row[2]].append(row)
        for source_type in sorted(grouped):
            picked = rng.sample(grouped[source_type], min(SAMPLE_PER_TYPE, len(grouped[source_type])))
            sample.extend(picked)
    write_csv(out / "balanced_sample_to_review.csv", header + [], sample)
    # Removals that LOOK like real short citations ("Re 12:9"): the most important rows to read.
    short_citation = re.compile(r"\b[A-Z][a-z]{1,2}\.?\s+\d+:\d+")
    suspicious = [r for r in rows if r[0] == "removed" and short_citation.search(r[5])]
    write_csv(out / "removed_that_look_real.csv", header, suspicious)
    lines = ["# Reference change evaluation", "",
             f"Database: {args.database}", f"Parser-derived rows stored now: {total_old:,}",
             f"Would be removed: {counts['removed']:,}", f"Would be added: {counts['added']:,}", "",
             "## By source type", ""]
    for source_type, c in sorted(by_type.items()):
        lines.append(f"- {source_type}: removed {c['removed']:,}, added {c['added']:,}")
    lines += ["", f"Removals that look like real short citations (read these first): {len(suspicious):,}", ""]
    lines.append("## Hand-verified (curated) links")
    if checked is None:
        lines.append(f"- {problem}")
    else:
        for chunk_id, ref, present in checked:
            lines.append(f"- chunk {chunk_id} {ref}: {'present' if present else 'MISSING'}")
    lines += ["", "A lower count alone is not an improvement. Read removed.csv and balanced_sample_to_review.csv."]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def run_searches(database, queries, limit):
    import query_bible_study as qbs
    original = qbs.DB_PATH
    qbs.DB_PATH = Path(database).resolve()
    try:
        outcome = {}
        for q in queries:
            results = qbs.run_query(q, limit=limit)
            passages = [p for r in results for p in r["passages"]]
            outcome[q] = {"sources": len(results), "passages": len(passages),
                          "cites": sum(1 for p in passages if p["evidence"].startswith("Cites")),
                          "top": [r["title"] for r in results[:5]]}
        return outcome
    finally:
        qbs.DB_PATH = original


def searches(args):
    queries = args.queries or DEFAULT_SEARCHES
    before, after = run_searches(args.before, queries, args.limit), run_searches(args.after, queries, args.limit)
    lines = ["# Search comparison (before -> after)", ""]
    for q in queries:
        b, a = before[q], after[q]
        lines.append(f"## {q}")
        lines.append(f"- sources {b['sources']} -> {a['sources']}; passages {b['passages']} -> {a['passages']}; "
                     f"passages that cite the verse {b['cites']} -> {a['cites']}")
        lines.append(f"- top before: {b['top']}")
        lines.append(f"- top after:  {a['top']}")
        lines.append("")
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    (out / "search_comparison.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("report"); r.add_argument("database"); r.add_argument("--out", required=True)
    r.add_argument("--registry"); r.add_argument("--seed", type=int, default=1)
    s = sub.add_parser("searches"); s.add_argument("before"); s.add_argument("after"); s.add_argument("--out", required=True)
    s.add_argument("--queries", nargs="*"); s.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    {"report": report, "searches": searches}[args.command](args)
