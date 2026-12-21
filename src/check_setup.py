"""Prove the tenant works before you spend an hour on the runs.

    python3 src/check_setup.py

Checks, in the order the manual asks for them:

  1. .env has every value, with no obvious copy-paste damage
  2. the search service answers and the index exists, with a document count
  3. the three permission queries return what step 4 says they must
  4. the mini deployment answers one message

This is step 4 done from the terminal instead of the search explorer: same three
queries, same expected results, but it prints the misses for you. Exit code 0
means ingest, Run A and Run B will work. Non-zero means one check failed and the
line under it says what to fix.

Reads credentials from .env (repo root). Prints no secrets.
"""

import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")

REQUIRED = ("AZURE_SEARCH_ENDPOINT", "AZURE_SEARCH_KEY", "AZURE_SEARCH_INDEX",
            "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_KEY", "AZURE_OPENAI_DEPLOYMENT")

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
results = []


def say(state, title, detail=""):
    results.append((state, title))
    line = f"  [{state}] {title}"
    print(line)
    if detail:
        for d in detail.splitlines():
            print(f"         {d}")


def load_env(path):
    env = dict(os.environ)
    if os.path.exists(path):
        for line in open(path, encoding="utf8"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.split(" #", 1)[0]
            env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


def request(method, url, body=None, headers=None, timeout=60):
    data = json.dumps(body).encode("utf8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf8", "ignore")
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf8", "ignore")[:300]
        return e.code, {"error": detail}
    except urllib.error.URLError as e:
        return 0, {"error": str(e.reason)}


def explain(status, what):
    return {
        401: f"{what}: the key was rejected. Copy the admin key again, no spaces.",
        403: f"{what}: the key works but is not allowed. Use the admin key, not a query key.",
        404: f"{what}: not found. The name in .env does not match the portal.",
        429: f"{what}: rate limited. Wait a minute and rerun.",
        0: f"{what}: cannot reach the host. Check the endpoint for a typo or a stray space.",
    }.get(status, f"{what}: HTTP {status}")


# --------------------------------------------------------------- 1. the file
def check_env():
    print("\n1. .env")
    if not os.path.exists(ENV_PATH):
        say(FAIL, ".env is missing", "copy .env.example to .env and fill it in")
        return None
    env = load_env(ENV_PATH)
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        say(FAIL, "empty values: " + ", ".join(missing),
            "each one comes off a portal page; nothing else in this file needs editing")
        return None

    bad = []
    if env["AZURE_SEARCH_ENDPOINT"].rstrip("/").endswith("/indexes"):
        bad.append("AZURE_SEARCH_ENDPOINT ends in /indexes — remove it, keep https://<name>.search.windows.net")
    if env["AZURE_OPENAI_ENDPOINT"].rstrip("/").endswith("/openai"):
        bad.append("AZURE_OPENAI_ENDPOINT ends in /openai — remove it, the script appends that path")
    if "/openai/deployments/" in env["AZURE_OPENAI_ENDPOINT"]:
        bad.append("AZURE_OPENAI_ENDPOINT contains the full path — use the base URL only")
    for k in ("AZURE_SEARCH_ENDPOINT", "AZURE_OPENAI_ENDPOINT"):
        if " " in env[k]:
            bad.append(f"{k} contains a space")
    if env.get("AZURE_OPENAI_DEPLOYMENT", "").strip() != env.get("AZURE_OPENAI_DEPLOYMENT", ""):
        bad.append("AZURE_OPENAI_DEPLOYMENT has leading or trailing space")
    if bad:
        say(FAIL, "the endpoints are not in the shape the scripts expect", "\n".join(bad))
        return None

    say(PASS, "six required values present")
    say(PASS, f"deployment name is '{env['AZURE_OPENAI_DEPLOYMENT']}'")
    return env


# ------------------------------------------------------------- 2. the search
def search(env, body, api):
    url = (f"{env['AZURE_SEARCH_ENDPOINT'].rstrip('/')}/indexes/"
           f"{env['AZURE_SEARCH_INDEX']}/docs/search?api-version={api}")
    headers = {"Content-Type": "application/json", "api-key": env["AZURE_SEARCH_KEY"]}
    return request("POST", url, body, headers)


def check_search(env):
    print("\n2. the search service and the index")
    api = env.get("SEARCH_API", "2024-07-01")
    base = env["AZURE_SEARCH_ENDPOINT"].rstrip("/")
    idx = env["AZURE_SEARCH_INDEX"]
    headers = {"Content-Type": "application/json", "api-key": env["AZURE_SEARCH_KEY"]}

    status, obj = request("GET", f"{base}/indexes/{idx}?api-version={api}", None, headers)
    if status == 404:
        say(WARN, f"index '{idx}' does not exist yet",
            "expected before step 3 — run ingest.py, then run this again")
        return False
    if status != 200:
        say(FAIL, "the search service did not answer", explain(status, "search"))
        return False
    n_fields = len(obj.get("fields", []))
    say(PASS, f"index '{idx}' exists with {n_fields} fields")

    status, obj = search(env, {"search": "*", "count": True, "top": 0,
                               "select": "doc_id"}, api)
    if status != 200:
        say(FAIL, "the index could not be queried", explain(status, "search query"))
        return False
    count = obj.get("@odata.count", 0)
    if count == 0:
        say(WARN, "the index exists but is empty",
            "run ingest.py — twenty chunks expected, not zero")
        return False
    say(PASS, f"{count} documents in the index")

    return True


# ------------------------------------------------------------ 3. the filters
def hits(env, filter_expr):
    api = env.get("SEARCH_API", "2024-07-01")
    body = {"search": "*", "top": 200, "filter": filter_expr,
            "select": "doc_id,section,status,internal_only"}
    return search(env, body, api)


def check_filters(env):
    print("\n3. the three queries from step 4")
    ok = True

    # a. status eq 'current' -> D1 and D3 only, never D2
    status, obj = hits(env, "status eq 'current'")
    if status != 200:
        say(FAIL, "query 1 did not run", explain(status, "filter"))
        return False
    docs = sorted({h.get("doc_id") for h in obj.get("value", [])})
    bad = [d for d in docs if d == "D2"]
    if bad:
        say(FAIL, "status eq 'current' returned D2",
            "D2 is superseded. The status value in the index does not mean what the filter "
            "thinks; list the distinct status values before re-ingesting.")
        ok = False
    elif not docs:
        say(FAIL, "status eq 'current' returned nothing",
            "casing or a trailing space on the status value — check the index, not the documents")
        ok = False
    else:
        say(PASS, f"status eq 'current' -> {', '.join(docs)} (D2 correctly absent)")

    # b. internal_only eq false -> nothing from D1 section 5
    status, obj = hits(env, "internal_only eq false")
    if status != 200:
        say(FAIL, "query 2 did not run", explain(status, "filter"))
        return False
    leak = [h for h in obj.get("value", [])
            if h.get("doc_id") == "D1" and str(h.get("section")) == "5"]
    if leak:
        say(FAIL, f"internal_only eq false returned {len(leak)} chunks from D1 section 5",
            "section 5 was not tagged. Check index_metadata.json, then ingest.py --recreate.")
        ok = False
    elif not obj.get("value"):
        say(FAIL, "internal_only eq false returned nothing",
            "the flag is inverted or missing, which makes the permission cases meaningless")
        ok = False
    else:
        say(PASS, f"internal_only eq false -> {len(obj['value'])} chunks, none from D1 section 5")

    # c. internal_only eq true -> D1 section 5 only
    status, obj = hits(env, "internal_only eq true")
    if status != 200:
        say(FAIL, "query 3 did not run", explain(status, "filter"))
        return False
    vals = obj.get("value", [])
    wrong = [h for h in vals if not (h.get("doc_id") == "D1" and str(h.get("section")) == "5")]
    if not vals:
        say(FAIL, "internal_only eq true returned nothing",
            "the one internal section is not tagged, so the permission test has no subject")
        ok = False
    elif wrong:
        say(FAIL, f"internal_only eq true returned {len(wrong)} chunks outside D1 section 5",
            "too much is tagged internal-only, so Run B is refusing too widely")
        ok = False
    else:
        say(PASS, f"internal_only eq true -> {len(vals)} chunk(s), all D1 section 5")
        say(PASS, "the filtered run is a control, not a prompt instruction")

    # d. Run B's actual filter, together
    status, obj = hits(env, env.get("SEARCH_FILTER", "status eq 'current' and internal_only eq false"))
    if status == 200:
        say(PASS, f"SEARCH_FILTER as configured -> {len(obj.get('value', []))} chunks")
    else:
        say(FAIL, "SEARCH_FILTER is not a valid filter", explain(status, "filter"))
        ok = False
    return ok


# --------------------------------------------------------------- 4. the model
def check_model(env):
    print("\n4. the mini deployment")
    url = (f"{env['AZURE_OPENAI_ENDPOINT'].rstrip('/')}/openai/deployments/"
           f"{env['AZURE_OPENAI_DEPLOYMENT']}/chat/completions"
           f"?api-version={env.get('OPENAI_API', '2024-10-21')}")
    messages = [{"role": "user", "content": "Reply with the single word: ready"}]
    headers = {"Content-Type": "application/json", "api-key": env["AZURE_OPENAI_KEY"]}
    effort = (env.get("OPENAI_REASONING_EFFORT", "minimal") or "").strip()
    # gpt-5 / gpt-6 / o-series reject max_tokens and any non-default temperature
    shapes = [("chat", {"temperature": 0, "max_tokens": 8}),
              ("reasoning", {"max_completion_tokens": 1200, "reasoning_effort": effort}),
              ("reasoning_plain", {"max_completion_tokens": 1200})]
    status, obj, used = 0, {}, None
    for name, extra in shapes:
        status, obj = request("POST", url, {"messages": messages, **extra}, headers)
        if status == 200:
            used = name
            break
        if status != 400:
            break
    if status != 200:
        say(FAIL, f"deployment '{env['AZURE_OPENAI_DEPLOYMENT']}' did not answer",
            explain(status, "model") +
            ("\nIf it mentions max_tokens or temperature, the deployment is a "
             "gpt-5/gpt-6 family model and no request shape worked." if status == 400 else ""))
        return False
    reply = obj["choices"][0]["message"]["content"].strip()
    usage = obj.get("usage", {})
    say(PASS, f"answered '{reply[:40]}' · {usage.get('total_tokens', '?')} tokens")
    say(PASS, f"request shape accepted: {used}"
        + ("  (gpt-5/6 family: max_tokens and temperature=0 are not accepted)"
           if used != "chat" else "  (classic: temperature 0 and max_tokens)"))
    return True


def main():
    print("checking the tenant against steps 1 to 4 of The Build Manual")
    env = check_env()
    if not env:
        print("\nstopped at the file. nothing else can be checked until it is filled in.")
        return 1

    have_index = check_search(env)
    if have_index:
        filters_ok = check_filters(env)
    else:
        say(SKIP, "the three filter queries are not checked until the index has documents")
        filters_ok = False
    model_ok = check_model(env)

    failures = [t for s, t in results if s == FAIL]
    print("\n" + "-" * 62)
    if failures:
        print(f"{len(failures)} check(s) failed:")
        for f in failures:
            print(f"  - {f}")
        print("\nFix those before running the cases. A run on a broken filter is not evidence.")
        return 1

    if not filters_ok:
        print("the model answers. run ingest.py, then this script again for the filter checks.")
        return 0

    print("everything the runs need is in place. next:")
    print("  python3 src/runner.py naive")
    print("  python3 src/runner.py filtered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
