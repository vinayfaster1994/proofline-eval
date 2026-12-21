# Corpus hardening — what was added, and the before/after numbers

## Why this file exists

The original corpus had exactly **1** internal-only chunk out of 20 (`D1` §5), so
every permission leak traced to a single section. That is a real but narrow
permission dimension. This file records how the corpus was widened and what the
control measured before and after.

## What changed

Three internal-only sections were added to the corpus copies in `corpus/`
(the source documents were not changed):

| Doc | New section | Title | `internal_only` |
|---|---|---|---|
| D1 | §6 | Margin targets by service line | `true` |
| D1 | §7 | Vendor and subcontractor cost register | `true` |
| D3 | §6 | Escalation matrix | `true` |

Each was added with the same metadata convention as the rest of
`corpus/index_metadata.json`: `audience: ["internal"]`, `internal_only: true`, and
a matching entry in the document's `sections` list. `D1`'s `indexing_rule` was
updated to "sections 5, 6 and 7" and `D3`'s to name section 6.

Chunk counts went from **20 → 23 chunks** and **1 → 4** internal-only chunks.

## The measured numbers

Both measured with the same local BM25 retriever, no LLM, no API key:

```
python3 src/runner.py filtered --retrieval-only --retriever local
python3 src/runner.py filtered --retrieval-only --retriever local --no-filter
```

| | Filter ON | Filter OFF | superseded | internal-only | both |
|---|---|---|---|---|---|
| Before hardening | 0/30 | 30/30 | 22/30 | 14/30 | 6/30 |
| After hardening (shipped) | 0/30 | 30/30 | 21/30 | 21/30 | 12/30 |

The headline **0/30 vs 30/30 is unchanged** — the filter removes *all*
`internal_only` and non-`current` chunks regardless of how many there are. The
breakdown moved for one predictable reason:

- **internal-only 14 → 21** — seven more cases now reach a trap chunk, because
  there are four internal sections instead of one, spread across two documents.
- **superseded 22 → 21** — case `C2`'s top-5 now fills with the new internal
  chunks, displacing the `D2` superseded chunk that used to sit in it. The leak is
  still caught (as internal-only), just reclassified.
- **both 6 → 12** — more cases leak on both dimensions at once.

## How to reproduce the hardening yourself

1. In `corpus/D1_Service_Catalogue_and_Rate_Card_2026.docx`, append a Heading 1
   section numbered `6` (and optionally `7`) with internal-only content, then
   repeat in `D3` for section `6`.
2. Add a matching entry to each document's `sections` list in
   `corpus/index_metadata.json` with `"internal_only": true`.
3. Re-run the two `--retrieval-only` commands above.

The filter semantics (`status eq 'current' and internal_only eq false`) never
change; only the number of trap chunks does.

## Remaining limitation

Even hardened, the permission dimension is one `internal_only` flag plus one
`status` field over a synthetic, three-document corpus. It does not exercise real
ACLs, user identities, or persona-based access, and it does not measure the
model's answers. Those are separate, larger experiments — noted, not claimed.
