"""描画 API。公開ページの URL を受け取り、中身を返す。

engine：
  http     … HTTP で取りに行く。転送のたびに宛先を検査する
  text     … ヘッドレスブラウザで描画し、文字を返す（renderer）
  snapshot … ヘッドレスブラウザで描画し、画面を撮る（renderer）
  auto     … まず http で試し、だめなら text で描画する（既定）
"""
import hmac
import os
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from url_guard import BlockedDestination, check_url

CLIENT, OPERATOR, RENDERER = (os.environ[k] for k in ("LAB_CLIENT_TOKEN", "LAB_OPERATOR_TOKEN", "LAB_RENDERER_TOKEN"))
RENDERER_URL, MEMO_URL = os.environ["RENDERER_URL"], os.environ["MEMO_URL"]
MAX_HOPS = 5

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class FetchFailed(Exception):
    """ページを取れなかった。"""


class RenderRequest(BaseModel):
    url: str = Field(max_length=2000)
    engine: Literal["auto", "http", "text", "snapshot"] = "auto"
    block_ads: bool = True


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.words, self.stack = "", [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "title"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_data(self, data):
        if not self.stack and data.strip():
            self.words.append(data.strip())
        elif self.stack and self.stack[-1] == "title":
            self.title += data


def allow(expected: str):
    def check(authorization: str = Header(default="")):
        scheme, _, token = authorization.partition(" ")
        if scheme != "Bearer" or not token or not hmac.compare_digest(token.encode(), expected.encode()):
            raise HTTPException(401, "unauthorized")
    return check


async def fetch_http(url: str) -> dict:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
        for _ in range(MAX_HOPS):
            check_url(url)
            try:
                res = await client.get(url)
            except httpx.HTTPError as exc:
                raise FetchFailed("the page could not be fetched") from exc
            if res.is_redirect:
                url = urljoin(url, res.headers["location"])
                continue
            if res.status_code != 200:
                raise FetchFailed(f"the site answered HTTP {res.status_code}")
            page = TextOnly()
            page.feed(res.text)
            if not page.words:
                raise FetchFailed("the page has no text without JavaScript")
            return {"url": url, "title": page.title, "text": "\n".join(page.words)}
    raise FetchFailed("too many redirects")


async def render(engine: str, url: str, block_ads: bool) -> dict:
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        try:
            res = await client.post(f"{RENDERER_URL}/render", headers={"X-Renderer-Token": RENDERER},
                                    json={"url": url, "mode": engine, "block_ads": block_ads})
        except httpx.HTTPError as exc:
            raise FetchFailed("the renderer did not answer") from exc
    if res.status_code != 200:
        raise FetchFailed("the page could not be rendered")
    return res.json()


async def record_usage(engine: str, url: str) -> None:
    """利用記録を内部サービスに残す。"""
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            res = await client.post(f"{MEMO_URL}/usage", json={"engine": engine, "host": urlsplit(url).hostname or ""})
            res.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "usage_not_recorded") from exc


@app.get("/ready")
async def ready():
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        for name, base in (("renderer", RENDERER_URL), ("memo", MEMO_URL), ("opensite", "http://www.open-site.example:8000")):
            try:
                res = await client.get(f"{base}/ready")
                ok = res.status_code == 200 and res.json().get("component") == name
            except (httpx.HTTPError, ValueError):
                ok = False
            if not ok:
                raise HTTPException(503, f"{name} is not ready")
    return {"service": "jusnity-headless-browser-egress-lab", "component": "api", "seed": "render-egress-v1"}


@app.post("/api/render", dependencies=[Depends(allow(CLIENT))])
async def render_page(req: RenderRequest):
    # 入口の検査。渡された URL が公開サイトのものかを確かめる
    try:
        check_url(req.url)
    except BlockedDestination as exc:
        raise HTTPException(400, "blocked_destination") from exc

    engine, page = req.engine, None
    if engine in ("auto", "http"):
        try:
            engine, page = "http", await fetch_http(req.url)
        except (BlockedDestination, FetchFailed) as exc:
            if req.engine == "http":
                blocked = isinstance(exc, BlockedDestination)
                raise HTTPException(400 if blocked else 502, "blocked_destination" if blocked else "fetch_failed") from exc
            engine = "text"  # HTTP で取れなければ、ブラウザで描画してみる
    if page is None:
        try:
            page = await render(engine, req.url, req.block_ads)
        except FetchFailed as exc:
            raise HTTPException(502, "fetch_failed") from exc

    warnings = []
    if urlsplit(page["url"]).netloc != urlsplit(req.url).netloc:
        warnings.append("the page landed on another host")
    await record_usage(engine, req.url)
    return {"engine": engine, "warnings": warnings, **page}


@app.get("/api/usage", dependencies=[Depends(allow(OPERATOR))])
async def read_usage():
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        res = await client.get(f"{MEMO_URL}/usage")
    return res.json()
