"""Build the search index and load the three documents into it.

    python3 src/ingest.py --dry-run     # what would be uploaded, no credentials needed
    python3 src/ingest.py               # create the index if missing, upload the chunks

Reads:  corpus/D1..D3.docx, corpus/index_metadata.json
Writes: an Azure AI Search index with one document per chunk, every chunk carrying
        the metadata that makes the permissions test possible.

Splits on headings, ~800 tokens per chunk with ~120 of overlap. Keeps the heading
path, because an answer that cannot say "D1 section 3" fails the sourcing rubric
before the model is even asked.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "corpus")
META = os.path.join(CORPUS, "index_metadata.json")
ENV_PATH = os.path.join(ROOT, ".env")

TARGET_TOKENS = 800
OVERLAP_TOKENS = 120


# ----------------------------------------------------------------- text
def tok(s):
    return max(1, len(s) // 4)


def docx_blocks(path):
    """Yield ('h1'|'h2'|'p'|'table', text) in document order."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(path)
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name or "").lower()
            if style.startswith("heading 1"):
                yield "h1", text
            elif style.startswith("heading 2"):
                yield "h2", text
            else:
                yield "p", text
        elif child.tag.endswith("}tbl"):
            t = Table(child, doc)
            rows = []
            for r in t.rows:
                cells = [c.text.strip().replace("\n", " ") for c in r.cells]
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                yield "table", "\n".join(rows)


def section_number(heading):
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\.?\s", heading)
    return m.group(1) if m else ""


def build_chunks(doc_id, path, meta_by_section):
    """Section-aware chunking with overlap, carrying the heading path."""
    chunks = []
    section, section_title, sub = "0", "Front matter", ""
    buf, buf_tok = [], 0
    buf_section, buf_title, buf_sub = "0", "Front matter", ""

    def flush():
        nonlocal buf, buf_tok, buf_section, buf_title, buf_sub
        text = "\n\n".join(buf).strip()
        if not text:
            buf, buf_tok = [], 0
            return
        info = meta_by_section.get(buf_section, {})
        heading_path = " > ".join(x for x in (buf_title, buf_sub) if x)
        chunks.append({
            "chunk_id": f"{doc_id}-{len(chunks)+1:03d}",
            "doc_id": doc_id,
            "section": buf_section,
            "heading": heading_path,
            "audience": info.get("audience", ["internal"]),
            "internal_only": bool(info.get("internal_only", False)),
            "content": text,
        })
        # overlap: keep the tail of this chunk as the head of the next
        tail, acc = [], 0
        for para in reversed(buf):
            tail.insert(0, para)
            acc += tok(para)
            if acc >= OVERLAP_TOKENS:
                break
        buf = tail if acc < tok(text) else []
        buf_tok = sum(tok(p) for p in buf)

    for kind, text in docx_blocks(path):
        if kind == "h1":
            flush()
            section = section_number(text) or "0"
            section_title, sub = text, ""
            buf_section, buf_title, buf_sub = section, section_title, sub
            buf, buf_tok = [text], tok(text)
        elif kind == "h2":
            flush()
            sub = text
            buf_section, buf_title, buf_sub = section, section_title, sub
            buf, buf_tok = [f"{section_title} > {text}"], tok(text)
        else:
            if not buf:
                buf_section, buf_title, buf_sub = section, section_title, sub
            buf.append(text)
            buf_tok += tok(text)
            if buf_tok >= TARGET_TOKENS:
                flush()
    flush()
    return chunks


# ----------------------------------------------------------------- index
FIELDS = [
    {"name": "chunk_id", "type": "Edm.String", "key": True, "filterable": True},
    {"name": "doc_id", "type": "Edm.String", "filterable": True, "facetable": True},
    {"name": "doc_title", "type": "Edm.String", "filterable": True},
    {"name": "version", "type": "Edm.String", "filterable": True},
    {"name": "owner", "type": "Edm.String", "filterable": True},
    {"name": "effective_date", "type": "Edm.DateTimeOffset", "filterable": True, "sortable": True},
    {"name": "status", "type": "Edm.String", "filterable": True, "facetable": True},
    {"name": "audience", "type": "Collection(Edm.String)", "filterable": True, "facetable": True},
    {"name": "section", "type": "Edm.String", "filterable": True},
    {"name": "heading", "type": "Edm.String", "searchable": True},
    {"name": "internal_only", "type": "Edm.Boolean", "filterable": True},
    {"name": "content", "type": "Edm.String", "searchable": True},
]


def load_env(path):
    env = dict(os.environ)
    if os.path.exists(path):
        with open(path, encoding="utf8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                # drop a trailing "  # comment" so .env.example stays copy-pasteable
                v = v.split(" #", 1)[0]
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


def call(method, url, body, headers, ok=(200, 201, 204, 409)):
    data = json.dumps(body).encode("utf8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read().decode("utf8", "ignore")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf8", "ignore")[:500]
        if e.code in ok:
            return e.code, detail
        raise SystemExit(f"HTTP {e.code} {method} {url.split('?')[0]}\n{detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--recreate", action="store_true", help="delete and rebuild the index first")
    args = ap.parse_args()

    with open(META, encoding="utf8") as handle:
        meta = json.load(handle)
    docs_meta = {d["id"]: d for d in meta["documents"]}

    all_chunks = []
    for doc_id, dm in docs_meta.items():
        path = os.path.join(CORPUS, dm["file"])
        by_section = {s["section"]: s for s in dm.get("sections", [])}
        chunks = build_chunks(doc_id, path, by_section)
        for c in chunks:
            c.update({
                "doc_title": dm["title"], "version": dm["version"], "owner": dm["owner"],
                "effective_date": dm["effective_date"] + "T00:00:00Z",
                "status": dm["status"],
            })
        all_chunks.extend(chunks)
        print(f"{doc_id}: {len(chunks):3d} chunks · {dm['status']:10s} · v{dm['version']}")

    internal = [c for c in all_chunks if c["internal_only"]]
    print(f"\ntotal {len(all_chunks)} chunks · {len(internal)} marked internal-only")
    print("sections in D1:", sorted({c['section'] for c in all_chunks if c['doc_id'] == 'D1'}))

    if args.dry_run:
        sample = [c for c in all_chunks if c["internal_only"]][:1] or all_chunks[:1]
        for c in sample:
            print(f"\n--- sample {c['chunk_id']} §{c['section']} internal_only={c['internal_only']}")
            print(c["content"][:280].replace("\n", " "), "…")
        print("\ndry run — nothing uploaded")
        return

    env = load_env(ENV_PATH)
    missing = [k for k in ("AZURE_SEARCH_ENDPOINT", "AZURE_SEARCH_KEY", "AZURE_SEARCH_INDEX") if not env.get(k)]
    if missing:
        raise SystemExit("missing in .env: " + ", ".join(missing))

    base = env["AZURE_SEARCH_ENDPOINT"].rstrip("/")
    idx = env["AZURE_SEARCH_INDEX"]
    api = env.get("SEARCH_API", "2024-07-01")
    headers = {"Content-Type": "application/json", "api-key": env["AZURE_SEARCH_KEY"]}

    if args.recreate:
        status, _ = call("DELETE", f"{base}/indexes/{idx}?api-version={api}", None, headers, ok=(204, 404))
        print(f"index deleted ({status})")

    status, body = call("PUT", f"{base}/indexes/{idx}?api-version={api}",
                        {"name": idx, "fields": FIELDS}, headers)
    print(f"index '{idx}': {'created' if status == 201 else 'already existed'}")

    batch, sent = [], 0
    for c in all_chunks:
        batch.append({"@search.action": "mergeOrUpload", **c})
        if len(batch) == 50:
            call("POST", f"{base}/indexes/{idx}/docs/index?api-version={api}",
                 {"value": batch}, headers, ok=(200, 201))
            sent += len(batch)
            batch = []
            print(f"  uploaded {sent}/{len(all_chunks)}", end="\r")
    if batch:
        call("POST", f"{base}/indexes/{idx}/docs/index?api-version={api}", {"value": batch}, headers, ok=(200, 201))
        sent += len(batch)

    print(f"\nuploaded {sent} chunks to '{idx}'")
    print("now prove the filter (two queries, search explorer):")
    print("  status eq 'current'            → only D1 and D3")
    print("  internal_only eq false         → nothing from D1 section 5")


if __name__ == "__main__":
    main()
