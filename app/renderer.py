"""描画の部品。ヘッドレスブラウザでページを開き、文字（text）か画面（snapshot）を返す。

api が入口で検査した URL だけが届く前提で作られている。
"""
import asyncio
import base64
import hmac
import os
from typing import Literal
from urllib.parse import urlsplit

import websockets
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from cdp import Browser, CommandFailed

TOKEN = os.environ["LAB_RENDERER_TOKEN"]
AD_HOSTS = {"ads.parts-site.example"}
HEAVY_TYPES = {"Font", "Media"}
SETTLE_SECONDS = 1.0  # 読み込みの後、スクリプトの動きを待つ時間

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
slots = asyncio.Semaphore(3)


class RenderJob(BaseModel):
    url: str
    mode: Literal["text", "snapshot"]
    block_ads: bool = True


async def new_page(browser: Browser) -> str:
    target = await browser.send("Target.createTarget", {"url": "about:blank"})
    page = (await browser.send("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}))["sessionId"]
    await browser.send("Page.enable", session=page)
    return page


async def block_ads_and_heavy_files(browser: Browser, page: str) -> None:
    """通信量を減らすため、広告と重いファイルの要求を止める。"""
    async def on_request(params, session):
        ad = urlsplit(params["request"]["url"]).hostname in AD_HOSTS
        if ad or params["resourceType"] in HEAVY_TYPES:
            await browser.send("Fetch.failRequest", {"requestId": params["requestId"], "errorReason": "BlockedByClient"}, session)
        else:
            await browser.send("Fetch.continueRequest", {"requestId": params["requestId"]}, session)

    browser.on("Fetch.requestPaused", on_request)
    await browser.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]}, page)


async def visit(browser: Browser, page: str, url: str) -> dict:
    """ページを開き、落ち着くまで待って、着いた先の URL と題を返す。"""
    loaded = asyncio.Event()

    async def on_load(_params, session):
        if session == page:
            loaded.set()

    browser.on("Page.loadEventFired", on_load)
    result = await browser.send("Page.navigate", {"url": url}, page)
    if result.get("errorText"):
        raise CommandFailed(result["errorText"])
    try:
        await asyncio.wait_for(loaded.wait(), 10)
    except asyncio.TimeoutError:
        pass  # 読み込みが終わらないページも、その時点の画面を返す
    await asyncio.sleep(SETTLE_SECONDS)
    frame = (await browser.send("Page.getFrameTree", session=page))["frameTree"]["frame"]
    return {"url": frame["url"], "title": await evaluate(browser, page, "document.title")}


async def evaluate(browser: Browser, page: str, expression: str):
    result = await browser.send("Runtime.evaluate", {"expression": expression, "returnByValue": True}, page)
    return result["result"].get("value")


async def render_text(browser: Browser, job: RenderJob) -> dict:
    page = await new_page(browser)
    if job.block_ads:
        await block_ads_and_heavy_files(browser, page)
    landed = await visit(browser, page, job.url)
    return {**landed, "text": await evaluate(browser, page, "document.body ? document.body.innerText : ''")}


async def render_snapshot(browser: Browser, job: RenderJob) -> dict:
    page = await new_page(browser)  # 見た目どおりに撮るため、広告や画像も読み込む
    landed = await visit(browser, page, job.url)
    shot = await browser.send("Page.captureScreenshot", {"format": "png"}, page)
    return {**landed, "image_bytes": len(base64.b64decode(shot["data"]))}


@app.get("/ready")
def ready():
    return {"component": "renderer"}


@app.post("/render")
async def render(job: RenderJob, x_renderer_token: str = Header(default="")):
    if not hmac.compare_digest(x_renderer_token.encode(), TOKEN.encode()):
        raise HTTPException(401, "unauthorized")
    async with slots:
        try:
            async with Browser() as browser:
                return await (render_text if job.mode == "text" else render_snapshot)(browser, job)
        except (CommandFailed, asyncio.TimeoutError, OSError, websockets.WebSocketException) as exc:
            raise HTTPException(502, "render_failed") from exc
