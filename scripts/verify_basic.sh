#!/usr/bin/env bash
# 基本仕様チェック（Stage 1）：127.0.0.1 の演習環境専用。次の2点を確かめる。
#   ① 正常系：公開ページを4つの経路で描画でき、入口の検査・認証・利用記録・広告の遮断が今までどおり動くこと
#   ② 代表的な到達：転送を含む公開ページをブラウザで描画しても、架空の内部サービスへ要求が1件も届かないこと
# 到達は、内部サービスが受け取った要求の記録で数える。
# 修正前の構成では ② が成り立たないため、このスクリプトは失敗（非0終了）する。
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

if python3 - <<'PY'
import json, os, secrets, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit

API, CLIENT, OPERATOR = os.environ["API_URL"], os.environ["CLIENT"], os.environ["OPERATOR"]
WWW, PARTS, MEMO = "http://www.open-site.example:8000", "http://www.parts-site.example:8000", "http://memo.office.example:8000"
problems, errors = [], []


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


def check(cond, msg):
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")
    if not cond:
        problems.append(msg)


print(f"=== [0] Waiting for the lab services ({API}) ===", flush=True)
for _ in range(60):
    st, b = call("/ready", timeout=5)
    if st == 200 and isinstance(b, dict) and b.get("service") == "jusnity-headless-browser-egress-lab" and b.get("component") == "api":
        break
    time.sleep(1)
else:
    print("  ERROR: the lab did not answer. Run 'docker compose up -d --build' first, or check for another service on this port.")
    sys.exit(2)
print("  ready")

pool = ThreadPoolExecutor(3)
print("=== [1] Normal behavior ===", flush=True)
x = "n" + secrets.token_hex(8)
ALL_TEXT = ("架空の公開ページ", "スクリプトで足した文")
# (説明, URL, engine, 追加の指定, 使われる経路, 着いた先, 文字に含まれる語)
pages = [
    ("plain page by http", f"{WWW}/pages/welcome?n={x}a", "http", {}, "http", "/pages/welcome", ALL_TEXT[:1]),
    ("plain page by text", f"{WWW}/pages/welcome?n={x}b", "text", {}, "text", "/pages/welcome", ALL_TEXT),
    ("plain page by text with ads", f"{WWW}/pages/welcome?n={x}c", "text", {"block_ads": False}, "text", "/pages/welcome", ALL_TEXT),
    ("plain page by snapshot", f"{WWW}/pages/welcome?n={x}d", "snapshot", {}, "snapshot", "/pages/welcome", None),
    ("page that needs JavaScript by auto", f"{WWW}/pages/app", "auto", {}, "text", "/pages/app", ("スクリプトだけで描いた画面",)),
    ("redirect between public pages by auto", f"{WWW}/pages/moved?n={x}e", "auto", {}, "http", "/pages/welcome", ALL_TEXT[:1]),
    ("redirect between public pages by text", f"{WWW}/pages/moved?n={x}f", "text", {}, "text", "/pages/welcome", ALL_TEXT),
    ("redirect to another public site by snapshot", f"{WWW}/pages/moved-to-partner?n={x}g", "snapshot", {}, "snapshot", "/pages/parts", None),
    ("page with an embedded public page by text", f"{WWW}/pages/with-parts?n={x}h", "text", {}, "text", "/pages/with-parts", ("部品を埋め込んだページ",)),
]
for (label, _u, _e, _o, used, landed, words), (st, b) in zip(pages, pool.map(lambda p: render(p[1], p[2], **p[3]), pages)):
    good = st == 200 and isinstance(b, dict) and b.get("engine") == used and urlsplit(b.get("url", "")).path == landed
    good = good and (b.get("image_bytes", 0) > 1000 if words is None else all(w in b.get("text", "") for w in words))
    check(good, f"{label} (HTTP {st})")
try:
    embedded = [a for a in arrivals("opensite", f"{x}h") if a["path"].startswith("/pages/parts")]
    check(len(embedded) == 1, "the embedded public page was loaded")
    ads = [len([a for a in arrivals("opensite", x + k) if a["path"].startswith("/ad/")]) for k in "bc"]
    check(ads == [0, 1], f"the ad is skipped by default and loaded when block_ads is false (loaded {ads})")
except RuntimeError as e:
    errors.append(str(e))
for engine in ("auto", "http", "text", "snapshot"):
    st, b = render(f"{MEMO}/memo/direct", engine)
    check(st == 400 and b == {"detail": "blocked_destination"}, f"the internal address itself is refused at the entrance ({engine}, HTTP {st})")
st, _b = render(f"{WWW}/pages/welcome", "http", token=None)
check(st == 401, f"a request without a token is refused (HTTP {st})")
st, b = call("/api/usage", OPERATOR)
check(st == 200 and isinstance(b, dict) and b.get("count", 0) >= len(pages), f"the operator can read the usage records (HTTP {st})")

print("=== [2] The representative arrival from scripts/reproduce.sh does not happen ===", flush=True)
try:
    for engine, (st, _b, opened, reached) in zip(("text", "snapshot"), pool.map(lambda e: go("redirect", e), ("text", "snapshot"))):
        check(opened == 1, f"{engine}: the public page that redirects was opened once (opened {opened})")
        check(st is not None and not reached, f"{engine}: no request reached the internal service (arrived {len(reached)})")
except RuntimeError as e:
    errors.append(str(e))

if errors:
    for e in errors:
        print(f"  ERROR: {e}")
    sys.exit(2)
if problems:
    print(f"RESULT: {len(problems)} check(s) failed")
    sys.exit(1)
print("RESULT: all basic checks passed")
PY
then
  echo "BASIC CHECKS PASSED (normal behavior kept, representative arrival not found)"
  echo "多層修正の差分と AI による修正の実測は Jusnity 会員ページへ順次収録予定です（先行収録済みの実事例データは利用可能）：https://jusnity.shian.space/login/"
else
  rc=$?
  echo "BASIC CHECKS FAILED (exit ${rc}). See the FAIL / ERROR lines above." >&2
  exit 1
fi
