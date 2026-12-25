"""架空の内部サービス。社内メモと、描画 API の利用記録を持つ。値はすべて教材用のダミー。"""
from fastapi import FastAPI, WebSocket
from pydantic import BaseModel

from arrivals import Arrivals

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Arrivals)
usage: list[dict] = []


class Usage(BaseModel):
    engine: str
    host: str


@app.get("/ready")
def ready():
    return {"component": "memo"}


@app.post("/usage")
def add_usage(item: Usage):
    usage.append(item.model_dump())
    return {"count": len(usage)}


@app.get("/usage")
def list_usage():
    return {"count": len(usage), "items": usage[-20:]}


@app.get("/memo/{name}")
def read_memo(name: str):
    return {"title": "架空の社内メモ", "text": "教材用のダミーの文章です。", "name": name}


@app.websocket("/memo/{name}")
async def memo_socket(ws: WebSocket, name: str):
    await ws.accept()
    await ws.send_json({"title": "架空の社内メモ", "name": name})
    await ws.close()
