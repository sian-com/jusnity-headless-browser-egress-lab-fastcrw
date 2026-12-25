"""架空の公開サイト。普通のページと、開いた後に別の URL へ通信するページを返す。

/go は「公開ページの中から別の宛先へ通信が起きる」場面を作るための教材用のページ。
行き先は、ラボの中の名前（.example）と私設アドレスだけに限る。
"""
import html
import ipaddress
import json
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from arrivals import Arrivals

WWW, PARTS, ADS = (f"http://{h}:8000" for h in ("www.open-site.example", "www.parts-site.example", "ads.parts-site.example"))
SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="20"><rect width="80" height="20" fill="#999"/></svg>'

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Arrivals)


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f'<!doctype html><html lang="ja"><head><meta charset="utf-8"><title>{title}</title></head><body>{body}</body></html>')


@app.get("/ready")
def ready():
    return {"component": "opensite"}


@app.get("/pages/welcome")
def welcome(n: str = ""):
    ad = html.escape(f"{ADS}/ad/banner?{urlencode({'n': n})}")
    return page("架空の公開ページ", f'<h1>架空の公開ページ</h1><p id="more"></p><img src="{ad}" alt="">'
                "<script>document.getElementById('more').textContent = 'スクリプトで' + '足した文'</script>")


@app.get("/pages/app")
def app_page():
    return page("架空のアプリ", '<div id="app"></div><script>document.getElementById("app").textContent = "スクリプトだけで" + "描いた画面"</script>')


@app.get("/pages/parts")
def parts():
    return page("架空の部品ページ", "<p>別のサイトの部品</p>")


@app.get("/pages/with-parts")
def with_parts(n: str = ""):
    src = html.escape(f"{PARTS}/pages/parts?{urlencode({'n': n})}")
    return page("部品を埋め込んだページ", f'<h1>部品を埋め込んだページ</h1><iframe src="{src}"></iframe>')


@app.get("/pages/moved")
def moved(n: str = ""):
    return RedirectResponse(f"{WWW}/pages/welcome?{urlencode({'n': n})}", 302)


@app.get("/pages/moved-to-partner")
def moved_to_partner(n: str = ""):
    return RedirectResponse(f"{PARTS}/pages/parts?{urlencode({'n': n})}", 302)


@app.get("/ad/banner")
def banner():
    return Response(SVG, media_type="image/svg+xml")


def lab_only(url: str) -> str:
    host = urlsplit(url).hostname or ""
    if host.endswith(".example"):
        return url
    try:
        if ipaddress.ip_address(host).is_private:
            return url
    except ValueError:
        pass
    raise HTTPException(400, "only destinations inside the lab are allowed")


@app.get("/go")
def go(kind: str, to: str, n: str = "", count: int = Query(1, ge=1, le=20)):
    # count は、ページが作る共有ワーカーの数（shared-worker のときだけ使う）
    lab_only(to)
    if kind == "redirect":
        return RedirectResponse(to, 302)
    js = json.dumps(to).replace("<", "\\u003c")
    attr = html.escape(to)
    nested = html.escape(f"{PARTS}/go?{urlencode({'kind': 'fetch', 'to': to, 'n': n})}")
    bodies = {
        "script": f"<script>setTimeout(() => {{ location.href = {js} }}, 50)</script>",
        "refresh": f'<meta http-equiv="refresh" content="0;url={attr}">',
        "frame": f'<iframe src="{attr}"></iframe>',
        "fetch": f"<script>fetch({js}, {{mode: 'no-cors'}}).catch(() => {{}})</script>",
        "image": f'<img src="{attr}" alt="">',
        "nested": f'<iframe src="{nested}"></iframe>',
        "popup": f"<script>window.open({js})</script>",
        "popup-noopener": f"<script>window.open({js}, '_blank', 'noopener')</script>",
        "worker": f"<script>new Worker(URL.createObjectURL(new Blob(['fetch(' + JSON.stringify({js}) + ', {{mode: \"no-cors\"}})'])))</script>",
        "shared-worker": f"<script>for (let i = 0; i < {count}; i++) new SharedWorker(URL.createObjectURL(new Blob(['fetch(' + JSON.stringify({js}) + ', {{mode: \"no-cors\"}})'])))</script>",
        "socket": f"<script>new WebSocket({js}.replace(/^http/, 'ws'))</script>",
    }
    if kind not in bodies:
        raise HTTPException(400, "unknown kind")
    return page("別の宛先へ通信するページ", f"<h1>別の宛先へ通信するページ</h1>{bodies[kind]}")
