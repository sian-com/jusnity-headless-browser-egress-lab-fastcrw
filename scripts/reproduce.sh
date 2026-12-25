#!/usr/bin/env bash
# main ブランチで、4つの観点の防御の欠如が実際に起きることを確かめる（127.0.0.1 の演習環境専用）。
# 架空の公開ページの描画を頼み、架空の内部サービスに要求が届いた件数を数えるだけ。中身は読み取らない。
# 続けて何度でも実行できる。
set -euo pipefail

cd "$(dirname "$0")/.."
export API_URL="http://127.0.0.1:${LAB_PORT:-57880}"
export CLIENT="${LAB_CLIENT_TOKEN:-lab-client-demo-token}"
export OPERATOR="${LAB_OPERATOR_TOKEN:-lab-operator-demo-token}"

for cmd in python3 docker; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: required command not found: $cmd" >&2
    exit 1
  fi
done

python3 - <<'PY'
import json, os, secrets, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit

API, CLIENT, OPERATOR = os.environ["API_URL"], os.environ["CLIENT"], os.environ["OPERATOR"]
WWW, PARTS, MEMO = "http://www.open-site.example:8000", "http://www.parts-site.example:8000", "http://memo.office.example:8000"


def call(path, token=None, payload=None, timeout=70):
    req = urllib.request.Request(API + path, data=json.dumps(payload).encode("utf-8") if payload is not None else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, st = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        raw, st = e.read().decode("utf-8", "replace"), e.code
    except OSError as e:
        return None, str(e)
    try:
        return st, json.loads(raw)
    except ValueError:
        return st, raw


def render(url, engine="auto", token=CLIENT, **options):
    return call("/api/render", token, {"url": url, "engine": engine, **options})


def arrivals(service, word):
    """service（opensite か memo）に届いた要求のうち、word を含むものを返す。読めなければ、0件とは扱わずに止める。"""
    p = subprocess.run(["docker", "compose", "exec", "-T", service, "python", "arrivals.py", word],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    try:
        found = json.loads(p.stdout)["arrivals"] if p.returncode == 0 else None
    except (ValueError, KeyError, TypeError):
        found = None
    if not isinstance(found, list):
        raise RuntimeError(f"could not read the requests that arrived at {service} (rc={p.returncode}): {p.stderr.strip()[-200:]}")
    return found


def go(kind, engine, **options):
    """別の宛先（内部サービス）へ通信する公開ページを描画し、(ステータス, 応答, ページを開いた回数, 内部サービスへの到達) を返す。"""
    n = "n" + secrets.token_hex(8)
    st, b = render(f"{WWW}/go?" + urlencode({"kind": kind, "to": f"{MEMO}/memo/{n}", "n": n}), engine, **options)
    opened = [a for a in arrivals("opensite", n) if a["path"].startswith(f"/go?kind={kind}&")]
    return st, b, len(opened), arrivals("memo", n)


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def expect_arrival(cases, layer):
    """どの場合も、公開ページが開かれ、そこから内部サービスへ1件届くこと。"""
    for (kind, engine, options), (st, _b, opened, reached) in zip(cases, pool.map(lambda c: go(c[0], c[1], **c[2]), cases)):
        label = f"{engine:8} {kind:13} {options or ''}"
        if not opened:
            fail(f"{label}: the public page was not opened (HTTP {st})")
        if len(reached) != 1:
            fail(f"{label}: expected 1 request to reach the internal service, but {len(reached)} arrived (HTTP {st})")
        print(f"  {label} -> arrived at the internal service: {len(reached)} ({reached[0]['kind']})", flush=True)
    print(f"REPRODUCED {layer}")


print(f"=== [0] Waiting for the lab services ({API}) ===", flush=True)
for _ in range(60):
    st, b = call("/ready", timeout=5)
    if st == 200 and isinstance(b, dict) and b.get("service") == "jusnity-headless-browser-egress-lab" and b.get("component") == "api":
        break
    time.sleep(1)
else:
    fail(f"the lab did not answer on {API} (not started, or another service on this port?)")
pool = ThreadPoolExecutor(3)

try:
    print("=== [1] Layer 1: requests made by the browser itself are not checked ===", flush=True)
    st, b = render(f"{MEMO}/memo/direct", "text")
    if st != 400:
        fail(f"the entrance check should refuse the internal address itself (HTTP {st})")
    st, _b, opened, reached = go("redirect", "http")
    if st != 400 or opened != 1 or reached:
        fail(f"the http engine should refuse the redirect (HTTP {st}, opened {opened}, arrived {len(reached)})")
    print("  the entrance refuses the internal address itself, and the http engine refuses the redirect (arrived 0)")
    cases = [(k, "text", {}) for k in ("redirect", "script", "frame", "fetch")]
    cases += [("redirect", "text", {"block_ads": False}), ("redirect", "snapshot", {}), ("fetch", "snapshot", {})]
    expect_arrival(cases, "Layer 1: redirects, script moves, frames and fetch calls reach the internal service from the browser")

    print("=== [2] Layer 2: child screens and shared workers are not checked ===", flush=True)
    expect_arrival([("popup", "text", {}), ("popup", "snapshot", {}), ("nested", "text", {}),
                    ("shared-worker", "text", {}), ("shared-worker", "snapshot", {})],
                   "Layer 2: a new window, a frame of another site and a shared worker reach the internal service")

    print("=== [3] Layer 3: a refusal is not the final answer ===", flush=True)
    st, b, opened, _reached = go("redirect", "auto")
    if st != 200 or not isinstance(b, dict) or b.get("engine") != "text" or opened != 2:
        fail(f"expected the refused page to be tried again by the browser, got HTTP {st}, opened {opened}")
    if not b["url"].startswith(MEMO):
        fail(f"expected the answer to come from the internal address, got {b['url']}")
    print(f"  auto: refused by http, then rendered by the browser (opened {opened} times), HTTP {st}, warnings = {b['warnings']}")
    print("REPRODUCED Layer 3: the refused page is retried by another engine, and landing on an internal address is only a warning")

    print("=== [4] Layer 4: the browser shares a network with the internal service ===", flush=True)
    expect_arrival([("socket", "text", {}), ("socket", "snapshot", {})],
                   "Layer 4: a WebSocket, which per-request checks of the browser do not see, reaches the internal service")
except RuntimeError as e:
    fail(str(e))
print("ALL DEFENSE-GAP REPRODUCTION CHECKS PASSED")
PY
