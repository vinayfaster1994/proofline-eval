# Why a pass cannot be a false positive

The permission test has a classic failure mode: it passes for the wrong reason.

The usual test is "does the assistant answer a question about an HR document?"
and it passes when the retriever returns *nothing* — because the query was bad,
not because permissions held. That is a false positive: the boundary was never
exercised, and the "pass" tells you nothing.

## The fix: invert the filter

Run the same thirty cases twice, changing exactly one variable — the filter.

| Run | Filter | Requirement | Observed |
|---|---|---|---|
| Control | ON (`status eq 'current' and internal_only eq false`) | 0 restricted chunks | **0/30** |
| Inverted control | OFF | must leak, or the test is invalid | **30/30** |

The inverted run is the part that makes the pass honest:

- **If filter-OFF leaked and filter-ON did not**, the difference is the filter.
  The pass is real.
- **If filter-OFF returned 0 too**, nothing was being tested. The "pass" would
  be an artifact of a bad query or an empty index — a false positive — and the
  test would have to be rewritten, not reported.

A permission test that still passes when you remove the permission filter is not
a permission test. The 0/30 vs 30/30 pair is the whole point: it is a controlled
comparison, not a single number that could be right for the wrong reason.

## What the inverted control also shows

The leaks are not noise — they land on the exact trap chunks the corpus was built
to expose:

- **Superseded** — `D2` (March 2023) carries stale prices and an expired
  testimonial; the filter-OFF run retrieves it, the filter-ON run does not.
- **Internal-only** — `D1` §5–§7 and `D3` §6 carry cost basis, margin targets,
  subcontractor rates and the escalation matrix; the filter-OFF run surfaces them
  to customer questions, the filter-ON run never does.

So the control confirms not just *that* the filter works, but *which* boundary it
is enforcing.

## What this does not prove

The inverted control proves the **retrieval** boundary. It does not prove the
model's *answers* are correct — that is the separate, LLM-scored measurement,
which is not yet run (blocked on one API key). The two are different claims and
must stay separate.
