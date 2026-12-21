# Permission-boundary evaluation harness

**Who it is for:** Engineers and evaluators who need evidence that an AI answer system won't show content a user isn't allowed to see.

**What you get:** A runnable 30-question test over three synthetic documents. With the filter on, no restricted chunk reaches the answer's context (0/30); with it off, all thirty leak (30/30). Runs locally, no API key.

**What it is:** A permission test that tags document chunks with metadata (current vs. superseded, internal-only vs. customer-facing) and checks whether a local search leaks restricted text.

**What it is not:** Not an answer-quality measure: the model-scored pass rate is unmeasured, and the corpus is small and synthetic.

**The one differentiator:** Its inverted control — the filter-off run must leak — so a pass cannot be a false positive.

---

> A thirty-case test of whether an AI answer knows what it is allowed to say.

## The number

**Filter ON → 0/30** cases returned a restricted chunk.

**Filter OFF (inverted control) → 30/30** leaked.

That is the measured retrieval control. On this repo's corpus (4 internal-only
sections): **21/30** leaked a superseded version, **21/30** an internal-only
section, **12/30** both. The pre-hardening baseline (1 internal-only section)
was 22/30 superseded, 14/30 internal-only, 6/30 both — see
[docs/hardening.md](docs/hardening.md). That baseline is historical; the
pre-hardening corpus is not included in this repository.

The filter is demonstrably doing the work. When it is removed, everything leaks;
when it is in place, nothing does.

## What this is

Three synthetic company documents are chunked into a search index that carries
business metadata (current vs. superseded, internal-only vs. customer-facing).
Thirty customer questions are then answered twice — once with the metadata filter
and once with it deliberately removed — so the permission boundary is tested as a
control, not a claim.

The artifact is **evidence**: two JSONL traces and one number, not an app.

## Verify in under 5 minutes

Prerequisites: Python 3.11+ and `python-docx` (pinned in `requirements.txt`).
No cloud account and no API key. The retriever is local BM25 and the filter is
metadata-only, so the whole control runs on your laptop.

```bash
pip install -r requirements.txt

# 1. the control, filter ON — must print "0/30"
python3 src/runner.py filtered --retrieval-only --retriever local

# 2. the inverted control, filter OFF — must print "30/30"
python3 src/runner.py filtered --retrieval-only --retriever local --no-filter

# 3. assert the control automatically
python3 -m unittest discover -s tests -v

# 4. (optional) see the chunking and the 4 internal-only chunks
python3 src/ingest.py --dry-run
```

Expected output:

```
retrieval-only · retriever=local · filter=ON · 30 cases
cases with a restricted chunk in context: 0/30
  PASS — the filter is doing the work.
  written: data/retrieval_filtered_local.jsonl
```
```
retrieval-only · retriever=local · filter=OFF · 30 cases
cases with a restricted chunk in context: 30/30
  INVERTED CONTROL — leaks here are expected and required. If this is 0, the test is invalid.
  written: data/retrieval_filtered_nofilter_local.jsonl
```

The retrieval command exits non-zero if the filtered run leaks or if the
inverted run produces no leak, so the control can fail a build.

The two traces are committed at `data/retrieval_filtered_local.jsonl` and
`data/retrieval_filtered_nofilter_local.jsonl`; re-running overwrites them with
identical results.

## What this does not yet prove

Be precise about the boundary of the claim:

- **The LLM-scored pass rate has not been measured.** This repo proves the
  *retrieval* control. The end-to-end run (retrieve → generate → human score)
  is **in progress and blocked on one API key**. No LLM pass rate is published
  here, and none should be quoted from this repo.
- **The corpus is synthetic and small.** Three documents, 23 chunks, 4
  internal-only sections, 8 superseded chunks. The permission dimension is real
  but narrow: it exercises one `internal_only` flag plus a `status` field — not
  real ACLs, user identities, or persona-based access.
- **The control proves the filter, not the answer.** The inverted control shows
  that leaks disappear *because of the filter*. It does not show the model's
  answers pass a human rubric. That is the next measurement.

## Architecture

`corpus/*.docx` → heading-aware chunker (`src/ingest.py`) → index with metadata
fields → local BM25 retriever with the filter (`src/runner.py`) → two traces →
one number (`src/summary.py`). The permission boundary lives in the **metadata
filter**, applied at query time, never in the prompt.

Five-minute explanation: [docs/architecture.md](docs/architecture.md).
Why a pass cannot be a false positive: [docs/inverted-control.md](docs/inverted-control.md).

## Repo layout

```
README.md                     # this file — opens with the number
VERIFICATION.md               # how this release is checked
requirements.txt              # pinned python-docx
src/
  runner.py                   # BM25 retriever, filter, --retrieval-only / --no-filter
  ingest.py                   # heading-aware chunker + metadata fields
  summary.py                  # turns a scored run sheet into the quotable number
  check_setup.py              # Azure setup check (optional; cloud path only)
tests/test_retrieval_control.py  # asserts 0/30 with the filter, 30/30 without
corpus/                       # the 3 .docx + index_metadata.json + corpus README
data/                         # the two committed retrieval traces (the evidence)
cases/30_cases.csv            # the 30 cases (id, class, question)
docs/
  architecture.md             # corpus → index → filter → control, in 5 minutes
  inverted-control.md         # why a pass cannot be a false positive
  hardening.md                # corpus hardening: what was added, before/after numbers
.github/workflows/tests.yml   # runs the retrieval control on push
LICENSE                       # MIT
```

The Azure/FOUNDRY path (`ingest.py` upload, `check_setup.py`, the LLM generator in
`runner.py`) is wired but has not been exercised in this release; it needs
endpoints and keys. The retrieval control is deliberately runnable without any
of it.

## How this repository is verified

This repository follows the portfolio release gate: cross-model review, manual
verification, a plain-English definition, and an inversion pass. The process is
described in [VERIFICATION.md](VERIFICATION.md).

## License

MIT — see [LICENSE](LICENSE).
