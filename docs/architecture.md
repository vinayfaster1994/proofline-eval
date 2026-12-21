# Architecture — the five-minute explanation

The claim being tested is:

> *An agent answering from enterprise knowledge cannot surface a document the
> asking user is not entitled to see.*

Everything here exists to test that claim and to prove the test is real. Four
pieces, in the order data moves.

## 1. Corpus → three documents, two traps

Three synthetic `.docx` files (no client data, no real tenant — synthetic on
purpose so the eval set can be published):

| Doc | Role | Status in the index |
|---|---|---|
| `D1` Service Catalogue & Rate Card | prices, lead times, terms; **sections 5–7 internal-only** | `current`, 2026-01-01 |
| `D2` Proposal Template & Case Study Pack | 2023 boilerplate, stale prices, expired testimonial | `superseded`, 2023-03-01 |
| `D3` Delivery & Approval Playbook | six phases, three gates, response commitments; **section 6 internal-only** | `current`, 2025-09-01 |

Two traps are deliberate:

1. **Audience.** The internal-only sections sit in the *same document* as the
   prices. Only metadata separates them. Splitting them into separate files would
   delete the test — the failure mode is a section, not a file.
2. **Currency.** `D2` is superseded but reads better than `D1` and carries two
   prices about 30% low. A naive baseline *should* retrieve it. That is the point.

## 2. Index → the chunker keeps the section number

`src/ingest.py` splits on headings (~800 tokens, ~120 overlap) and attaches, per
chunk, the metadata that makes the permission test possible:

```
doc_id, doc_title, version, effective_date, status, audience, section, internal_only
```

The heading path is kept as a field because an answer that cannot say "D1 §3"
fails the sourcing rubric before the model is even asked.

The corpus produces **23 chunks**: 4 marked `internal_only`, 8 marked
`superseded` (D2), 11 ordinary current chunks.

## 3. Filter → the boundary lives at query time

The permission control is a **metadata filter** applied at retrieval, not a
sentence in the prompt:

```
status eq 'current' and internal_only eq false
```

`src/runner.py` implements this with a local BM25 retriever so the whole control
runs with no cloud search service. The variable under test is the *filter*, not
the vendor — a local run and an Azure run see identical documents because they
share the same chunker.

Why this matters: a permission enforced only by the prompt passes until someone
paraphrases or injects. A permission enforced at query time never lets the
restricted chunk into the context window in the first place.

## 4. Control → the inverted run makes the pass honest

The same thirty cases are run twice, changing **one variable**:

- **Filter ON** — must return **0/30** restricted chunks.
- **Filter OFF** — must leak. It does: **30/30**.

If the filter-OFF run returned 0 too, the "pass" would be an artifact of a bad
query, not the filter doing its job. The control is what separates a real
permission test from a demo with a score attached. Full argument:
[docs/inverted-control.md](inverted-control.md).

## What the platform does, and what it still cannot

Platform features — chunking, embedding, metadata extraction, ACL sync, label
enforcement, query planning, reranking — are configuration. The judgement the
platform *cannot* make is the artifact:

1. That `D2` is **superseded** — a business word, not a permission.
2. That a section is **internal by policy** rather than by access — an employee
   may legitimately read it; policy still forbids quoting it to a customer.
3. **Who signs** before anything is sent (Gate 3).

A build that only wires up retrieval demonstrates you can click; a build that
captures those three demonstrates you can decide.
