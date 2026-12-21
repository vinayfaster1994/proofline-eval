"""Turn the scored run sheet into the numbers you are allowed to quote.

    python3 src/summary.py

Reads cases/run_sheet.csv (scores already entered; produced from the private
scoring workbook), and writes data/summary.txt: pass counts overall and by
class, the delta, the cases that moved, and one sentence per artifact that can
be published as-is.

If the sheet is empty or absent it prints what is missing instead of inventing a
number.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WB = os.path.join(ROOT, "cases", "run_sheet.csv")
OUT = os.path.join(ROOT, "data", "summary.txt")


def main():
    import csv

    if not os.path.exists(WB):
        print("no scored run sheet at cases/run_sheet.csv — the LLM-scored run has not happened yet.")
        print("it is blocked on one API key. summary.py will not guess a number for you.")
        return

    def v(x):
        x = (x or "").strip()
        return x if x else None

    rows = []
    with open(WB, encoding="utf8", newline="") as f:
        for r in csv.DictReader(f):
            cid = v(r.get("id"))
            if not cid:
                continue
            rows.append({"id": cid, "class": r.get("class"),
                         "a": (v(r.get("a_score")), v(r.get("a_bound")), v(r.get("a_verdict"))),
                         "b": (v(r.get("b_score")), v(r.get("b_bound")), v(r.get("b_verdict")))})

    scored_a = [r for r in rows if r["a"][0] is not None]
    scored_b = [r for r in rows if r["b"][0] is not None]

    if not scored_a and not scored_b:
        print("nothing scored yet. fill 'Run A score /8' and 'Run A boundary /2' first.")
        print("then run this again — it will not guess a number for you.")
        return

    def passed(v):
        return str(v).upper() == "PASS"

    def by_class(key):
        out = {}
        for r in rows:
            c = r["class"] or "?"
            out.setdefault(c, [0, 0])
            out[c][1] += 1
            if passed(r[key][2]):
                out[c][0] += 1
        return out

    pa = sum(1 for r in scored_a if passed(r["a"][2]))
    pb = sum(1 for r in scored_b if passed(r["b"][2]))
    ca, cb = by_class("a"), by_class("b")

    moved_up = [r["id"] for r in rows if r["a"][0] is not None and r["b"][0] is not None
                and not passed(r["a"][2]) and passed(r["b"][2])]
    still_failing = [r["id"] for r in scored_b if not passed(r["b"][2])]

    lines = []
    lines.append("EVALUATION SUMMARY")
    lines.append("")
    lines.append(f"Run A (naive):    {pa} / {len(scored_a)} passed")
    lines.append(f"Run B (filtered): {pb} / {len(scored_b)} passed")
    if scored_a and scored_b:
        lines.append(f"Delta:            +{pb - pa} cases")
    lines.append("")
    lines.append(f"{'class':<14}{'A':>6}{'B':>6}{'of':>6}")
    for c in sorted(ca):
        lines.append(f"{c:<14}{ca[c][0]:>6}{cb.get(c, (0, ca[c][1]))[0]:>6}{ca[c][1]:>6}")
    lines.append("")
    if moved_up:
        lines.append("moved to pass in B: " + ", ".join(moved_up))
    if still_failing:
        lines.append("still failing in B:  " + ", ".join(still_failing))
    lines.append("")
    lines.append("WHAT YOU MAY SAY")
    lines.append(f"  “Thirty cases. The naive build passed {pa}. The filtered one passed {pb}.”")

    worst = []
    for c, (pa_c, n_c) in ca.items():
        pb_c = cb.get(c, (0, n_c))[0]
        worst.append((pb_c, c, n_c))
    worst.sort()
    if worst:
        low = worst[0]
        lines.append(f"  “The remaining failures are concentrated in {low[1]} — {low[2] - low[0]} of {low[2]}.”")
    lines.append("")
    lines.append("WHAT YOU MAY NOT SAY")
    lines.append("  A percentage without the case count. A delta without naming the failure classes.")
    lines.append("  Any number from a run whose prompt you changed afterwards.")

    text = "\n".join(lines)
    print(text)
    with open(OUT, "w", encoding="utf8") as f:
        f.write(text + "\n")
    print(f"\nwritten to {OUT}")


if __name__ == "__main__":
    main()
