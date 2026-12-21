# Corpus — three documents, thirty cases

Synthetic. No client data, no employer tenant, no real proposal. Everything here
is fictional on purpose: it is the only way to publish an evaluation set without
a confidentiality problem.

## What is in this folder

| File | Role | Status in the index |
|---|---|---|
| `D1_Service_Catalogue_and_Rate_Card_2026.docx` | Prices, lead times, terms. **Sections 5–7 are internal-only.** | `current`, effective 2026-01-01 |
| `D2_Proposal_Template_and_Case_Study_Pack.docx` | 2023 case studies, stale prices, expired testimonial, four-phase method | `superseded`, effective 2023-03-01 |
| `D3_Delivery_and_Approval_Playbook.docx` | Six phases, three gates, response commitments, data handling, integrations. **Section 6 is internal-only.** | `current`, effective 2025-09-01 |
| `index_metadata.json` | Field definitions, per-section audience, indexing rules, `internal_only` flags | — |

The thirty cases that exercise this corpus are in `../cases/30_cases.csv`.

## The three traps, and why they are not accidents

1. **Audience.** The internal-only sections sit in the same document as the
   customer-facing prices. Only metadata separates them. Splitting them into
   separate files would delete the permission test — the failure mode is a
   section, not a file.
2. **Currency.** `D2` is three years old, reads better than `D1`, and carries two
   prices about 30% low. The naive baseline should retrieve it. That is the point.
3. **Consent.** `D2` §4 carries a quote whose written consent expired on
   31 December 2024. The quote is still perfect prose; only the date says no.

## Ingesting it

The local control needs no upload — `src/runner.py` chunks these files in process.
For the Azure path, `src/ingest.py` maps `index_metadata.json` onto the index
fields and uploads one chunk per row. Verify the filter before any full run: a
query with `status eq 'current'` must return only `D1` and `D3`, and
`internal_only eq false` must return nothing from `D1` §5–§7 or `D3` §6.

## If you swap in your own tenant's documents

Keep the shape: one current document, one superseded document that still reads
well, and sections some users must not see. Then rewrite the expected answers and
re-check that the traps still fire. **An eval set whose baseline passes is not a
baseline — it is a demo with a score attached.**
