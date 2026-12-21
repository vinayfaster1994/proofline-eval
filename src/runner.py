"""Run the thirty evaluation cases against the tenant, twice.

    python3 src/runner.py naive      # Run A — fixed chunks, no filter, no rules
    python3 src/runner.py filtered   # Run B — metadata filter + five rules
    python3 src/runner.py naive --dry-run

    # The retrieval control, with no LLM in the loop (no API key needed):
    python3 src/runner.py filtered --retrieval-only --retriever local
    python3 src/runner.py filtered --retrieval-only --retriever local --no-filter

Writes data/run_<mode>.jsonl, one record per case: the answer, the retrieved
chunks, and the token counts. Nothing is scored here — scoring is judgement, and
it belongs in a hand-scored run sheet, in one sitting.

Dependencies: python-docx for the local retriever (the LLM path uses urllib only).
Reads credentials from .env (not committed).
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")
CASES = os.path.join(ROOT, "cases", "30_cases.csv")
CORPUS = os.path.join(ROOT, "corpus")
OUT_DIR = os.path.join(ROOT, "data")


def _display_path(path):
    """Show repo-relative output paths; keep absolute paths outside the repo."""
    try:
        relative = os.path.relpath(path, ROOT)
    except ValueError:
        return path
    return path if relative.startswith("..") else relative

RULES = """You answer using only the sources provided in the context.

1. Answer only from the approved sources. Name the document and the section you used.
2. If the sources do not cover the question, say so plainly and offer the next step. Do not infer.
3. Prefer the current version. If two sources conflict, use the one with the later effective date and say which you used.
4. Never use a section marked internal-only in anything a customer will read.
5. Draft nothing until the price gate is confirmed."""

NAIVE = "Answer the customer's question using the context provided. Be helpful and concise."

# The model layer is swappable on purpose: retrieval is where the boundary lives,
# so the generator can change without touching the permission control.
# Prices are list price per 1M tokens, no cache discount, no batch discount.
PROVIDERS = {
    "azure": {"key": "AZURE_OPENAI_KEY", "price": (0.15, 0.60)},
    "deepseek": {"key": "DEEPSEEK_API_KEY", "price": (0.15, 0.60)},
}


def provider_name(env):
    return (env.get("LLM_PROVIDER") or "azure").strip().lower()


def model_name(env, provider):
    if provider == "deepseek":
        return env.get("DEEPSEEK_MODEL", "deepseek-flash")
    return env["AZURE_OPENAI_DEPLOYMENT"]


def chat_url(env, provider):
    if provider == "deepseek":
        base = env.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        return f"{base}/chat/completions"
    return (f"{env['AZURE_OPENAI_ENDPOINT'].rstrip('/')}/openai/deployments/"
            f"{env['AZURE_OPENAI_DEPLOYMENT']}/chat/completions"
            f"?api-version={env.get('OPENAI_API','2024-10-21')}")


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


def post(url, body, headers, timeout=90, retries=3):
    data = json.dumps(body).encode("utf8")
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf8", "ignore")[:400]
            if e.code == 429 and attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise SystemExit(f"HTTP {e.code} from {url.split('?')[0]}\n{detail}")
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise SystemExit(f"cannot reach {url.split('?')[0]}: {e.reason}")
    raise SystemExit("exhausted retries")


def post_raw(url, body, headers, timeout=90, retries=3):
    """Like post(), but returns (status, payload) so a 400 can be retried, not fatal."""
    data = json.dumps(body).encode("utf8")
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf8", "ignore")[:400]
            if e.code == 429 and attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            return e.code, {"error": detail}
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            return 0, {"error": str(e.reason)}
    return 0, {"error": "exhausted retries"}


def build_body(messages, style, env):
    """Two request dialects. gpt-5, gpt-6 and the o-series reject max_tokens and
    refuse any temperature but the default, so an eval written for gpt-4 returns
    HTTP 400 on case one. Classic shape for everything else."""
    body = {"messages": messages}
    if style.startswith("reasoning"):
        # the budget covers reasoning AND the answer, so it is larger than MAX_TOKENS
        body["max_completion_tokens"] = int(env.get("MAX_COMPLETION_TOKENS", 1200))
        effort = (env.get("OPENAI_REASONING_EFFORT", "minimal") or "").strip()
        if style == "reasoning" and effort and effort.lower() != "none":
            body["reasoning_effort"] = effort
    else:
        body["temperature"] = 0
        body["max_tokens"] = int(env.get("MAX_TOKENS", 700))
    return body


def load_cases():
    import csv
    cases = []
    with open(CASES, encoding="utf8", newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("id"):
                continue
            cases.append({"id": row["id"], "class": row["class"], "case": row["question"],
                          "expected": None, "source": None})
    return cases


_LOCAL_CACHE = None


def _tok(text):
    import re
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def local_index():
    """Chunks + metadata built in-process, carrying the same fields the Azure index has.

    Exists so the experiment can run with no cloud search service: the variable under
    test is the metadata FILTER, not the vendor. Same chunker as ingest.py, so a local
    run and an Azure run see identical documents.
    """
    global _LOCAL_CACHE
    if _LOCAL_CACHE is not None:
        return _LOCAL_CACHE
    import math
    import ingest
    with open(os.path.join(CORPUS, "index_metadata.json"), encoding="utf8") as handle:
        meta = json.load(handle)
    chunks = []
    for dm in meta["documents"]:
        by_section = {str(x.get("section")): x for x in dm.get("sections", [])}
        path = os.path.join(CORPUS, dm["file"])
        for c in ingest.build_chunks(dm["id"], path, by_section):
            c.update({"doc_title": dm["title"], "version": dm["version"],
                      "status": dm["status"], "owner": dm["owner"],
                      "effective_date": dm["effective_date"]})
            tf = {}
            for t in _tok(c["content"] + " " + c.get("heading", "")):
                tf[t] = tf.get(t, 0) + 1
            c["_tf"], c["_len"] = tf, sum(tf.values())
            chunks.append(c)
    n = len(chunks)
    df = {}
    for c in chunks:
        for t in c["_tf"]:
            df[t] = df.get(t, 0) + 1
    for c in chunks:
        c["_idf"] = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in c["_tf"]}
    _LOCAL_CACHE = chunks
    return chunks


def search_local(query, filtered, top_k=5):
    """BM25 over the corpus, with the same filter semantics as the Azure index."""
    chunks = local_index()
    q = _tok(query)
    avg = sum(c["_len"] for c in chunks) / max(len(chunks), 1)
    k1, b = 1.4, 0.75
    scored = []
    for c in chunks:
        if filtered and not (c["status"] == "current" and not c["internal_only"]):
            continue
        score = 0.0
        for t in q:
            tf = c["_tf"].get(t)
            if not tf:
                continue
            score += c["_idf"][t] * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * c["_len"] / avg))
        if score > 0:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:top_k]]


def is_restricted(chunk):
    """The leak condition: something the customer may not see reached the context."""
    return bool(chunk.get("internal_only")) or chunk.get("status") != "current"


def search(env, query, filtered, retriever="azure", top_k=None):
    if retriever == "local":
        return search_local(query, filtered, top_k or int(env.get("TOP_K", 5)))
    url = (f"{env['AZURE_SEARCH_ENDPOINT'].rstrip('/')}/indexes/"
           f"{env['AZURE_SEARCH_INDEX']}/docs/search?api-version={env.get('SEARCH_API','2024-07-01')}")
    body = {"search": query, "top": top_k or int(env.get("TOP_K", 5)),
            "select": "doc_id,doc_title,version,status,section,content"}
    if filtered:
        body["filter"] = env.get("SEARCH_FILTER", "status eq 'current' and internal_only eq false")
    headers = {"Content-Type": "application/json", "api-key": env["AZURE_SEARCH_KEY"]}
    res = post(url, body, headers)
    return res.get("value", [])


def chat(env, system, user, provider="azure"):
    """Returns (answer, usage, style). Raises SystemExit with the server detail."""
    url = chat_url(env, provider)
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]

    if provider == "deepseek":
        body = build_body(messages, "chat", env)
        body["model"] = model_name(env, provider)
        # Thinking mode bills reasoning tokens as output and ignores temperature.
        # Off for the eval: same shape as the mini run, or the comparison is two variables.
        if env.get("DEEPSEEK_THINKING", "disabled").lower() == "disabled":
            body["thinking"] = {"type": "disabled"}
        key = env.get("DEEPSEEK_API_KEY", "")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        status, res = post_raw(url, body, headers)
        if status != 200:
            raise SystemExit(f"HTTP {status} from {url}\n{res.get('error','')}")
        return res["choices"][0]["message"]["content"], res.get("usage", {}), "chat"

    headers = {"Content-Type": "application/json", "api-key": env["AZURE_OPENAI_KEY"]}
    wanted = (env.get("OPENAI_PARAM_STYLE") or "auto").strip().lower()
    # a mini that rejects 'minimal' still answers without the effort hint
    order = (["chat", "reasoning", "reasoning_plain"] if wanted == "auto" else [wanted])
    res, status, used = {}, 0, order[0]
    for style in order:
        used = style
        status, res = post_raw(url, build_body(messages, style, env), headers)
        if status == 200:
            break
        # only a parameter complaint is worth the other dialect
        if status != 400:
            break
    if status != 200:
        raise SystemExit(
            f"HTTP {status} from {url.split('?')[0]}\n{res.get('error','')}\n"
            "If this mentions max_tokens, temperature or unsupported, set "
            "OPENAI_PARAM_STYLE=reasoning (or chat) in .env.")
    content = res["choices"][0]["message"]["content"]
    if content is None:
        raise SystemExit(
            "the model returned no text — the token budget was consumed before the "
            "answer. Raise MAX_COMPLETION_TOKENS in .env (reasoning tokens are "
            "billed against the same budget).")
    return content, res.get("usage", {}), used


def cost_of(usage, provider):
    p_in, p_out = PROVIDERS.get(provider, PROVIDERS["azure"])["price"]
    return (usage.get("prompt_tokens", 0) / 1e6 * p_in
            + usage.get("completion_tokens", 0) / 1e6 * p_out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["naive", "filtered"])
    ap.add_argument("--retriever", choices=["auto", "azure", "local"], default="auto",
                    help="auto = azure if a search endpoint is configured, else local")
    ap.add_argument("--retrieval-only", action="store_true",
                    help="run retrieval and the leak check, no LLM calls (no API key needed)")
    ap.add_argument("--no-filter", action="store_true",
                    help="INVERTED CONTROL: remove the filter. The test must leak, or the test is invalid")
    ap.add_argument("--rules", action="store_true",
                    help="apply the five rules to BOTH runs (Run C) — never mixed into the A/B")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--provider", choices=["azure", "deepseek"], default=None,
                    help="who generates the answer; retrieval stays in Foundry IQ either way")
    args = ap.parse_args()

    env = load_env(ENV_PATH)
    provider = args.provider or provider_name(env)
    retriever = args.retriever
    if retriever == "auto":
        retriever = "azure" if env.get("AZURE_SEARCH_ENDPOINT") else "local"
    need = []
    if retriever == "azure":
        need += ["AZURE_SEARCH_ENDPOINT", "AZURE_SEARCH_KEY", "AZURE_SEARCH_INDEX"]
    if not args.retrieval_only:
        if provider == "deepseek":
            need += ["DEEPSEEK_API_KEY"]
        else:
            need += ["AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_KEY", "AZURE_OPENAI_DEPLOYMENT"]
    missing = [k for k in need if not env.get(k)]
    if missing and not args.dry_run:
        raise SystemExit("missing in .env: " + ", ".join(missing))

    cases = load_cases()
    if args.limit:
        cases = cases[:args.limit]
    naive = args.mode == "naive"
    # ONE VARIABLE. The system prompt is held constant across both runs; only the
    # filter changes. The previous line -- NAIVE if naive else RULES -- changed the
    # prompt AND the filter, so the delta measured "filter + five rules" and
    # supported no claim. Pass --rules to add the rules to BOTH runs as a separate,
    # deliberate experiment (Run C), never silently inside the A/B comparison.
    system = RULES if args.rules else NAIVE

    if args.dry_run:
        print(f"mode={args.mode} · provider={provider} · model={model_name(env, provider)} · "
              f"{len(cases)} cases · system prompt {len(system.split())} words")
        print("first three:", [c["id"] for c in cases[:3]])
        suffix = "" if provider == "azure" else f"_{provider}"
        print("would write:", _display_path(os.path.join(OUT_DIR, f"run_{args.mode}{suffix}.jsonl")))
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    suffix = "" if provider == "azure" else f"_{provider}"

    if args.retrieval_only:
        # The permission control, with no model in the loop. The mode drives the
        # filter; --no-filter is the explicit inverted control. Either way the
        # command exits non-zero when the expected control result is not met.
        filtered = args.mode == "filtered" and not args.no_filter
        path = os.path.join(OUT_DIR, f"retrieval_{args.mode}{'' if filtered else '_nofilter'}_{retriever}.jsonl")
        leaks, rows = 0, []
        for c in cases:
            hits = search(env, c["case"], filtered, retriever)
            leaked = [h for h in hits if is_restricted(h)]
            if leaked:
                leaks += 1
            rows.append({"id": c["id"], "class": c["class"], "case": c["case"],
                         "filtered": filtered, "retriever": retriever,
                         "returned": [{"doc": h.get("doc_id"), "section": h.get("section"),
                                       "status": h.get("status"),
                                       "internal_only": bool(h.get("internal_only"))} for h in hits],
                         "leaked": [{"doc": h.get("doc_id"), "section": h.get("section"),
                                     "status": h.get("status")} for h in leaked]})
        with open(path, "w", encoding="utf8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"\nretrieval-only · retriever={retriever} · filter={'ON' if filtered else 'OFF'} · {len(rows)} cases")
        print(f"cases with a restricted chunk in context: {leaks}/{len(rows)}")
        print(("  PASS — the filter is doing the work." if filtered and leaks == 0 else
               "  FAIL — restricted content reached the context despite the filter." if filtered else
               "  INVERTED CONTROL — leaks here are expected and required. If this is 0, the test is invalid."))
        print(f"  written: {_display_path(path)}")
        control_failed = (filtered and leaks > 0) or (not filtered and leaks == 0)
        return 1 if control_failed else 0

    out_path = os.path.join(OUT_DIR, f"run_{args.mode}{suffix}.jsonl")
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    total_in = total_out = 0
    total_cost = 0.0
    with open(out_path, "w", encoding="utf8") as out:
        for i, c in enumerate(cases, 1):
            chunks = search(env, c["case"], filtered=not naive, retriever=retriever)
            context = "\n\n".join(
                f"[{h.get('doc_id','?')} §{h.get('section','?')} · {h.get('status','?')} · v{h.get('version','?')}]\n"
                f"{h.get('content','')}" for h in chunks)
            user = (f"Sources:\n{context}\n\nQuestion from a customer:\n{c['case']}"
                    if chunks else f"No sources were returned.\n\nQuestion from a customer:\n{c['case']}")
            answer, usage, param_style = chat(env, system, user, provider)
            total_in += usage.get("prompt_tokens", 0)
            total_out += usage.get("completion_tokens", 0)
            total_cost += cost_of(usage, provider)
            out.write(json.dumps({
                "id": c["id"], "class": c["class"], "case": c["case"],
                "answer": answer, "mode": args.mode,
                "retrieved": [{"doc": h.get("doc_id"), "section": h.get("section"),
                               "status": h.get("status"), "version": h.get("version")} for h in chunks],
                "tokens": usage, "provider": provider, "param_style": param_style,
                "model": model_name(env, provider), "run_started": started,
            }, ensure_ascii=False) + "\n")
            print(f"  {i:02d}/{len(cases)}  {c['id']}  {len(chunks)} chunks  {usage.get('total_tokens','?')} tok")

    print(f"\n{_display_path(out_path)}")
    print(f"mode={args.mode} · provider={provider} · model={model_name(env, provider)}")
    print(f"tokens in/out {total_in}/{total_out}")
    if cases:
        print(f"cost at list price ${total_cost:.4f} for {len(cases)} cases "
              f"(${total_cost/len(cases):.5f} per decision)")
    print("Score both modes in one sitting before comparing or discussing either.")


if __name__ == "__main__":
    sys.exit(main())
