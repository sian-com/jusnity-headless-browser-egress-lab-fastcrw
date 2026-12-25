"""届いた要求の記録（opensite と memo で使う）。

コンテナの中で `python arrivals.py <文字列>` を実行すると、パスとクエリにその文字列を含む要求の一覧を JSON で返す。
"""
import json
import sys

LOG = "/tmp/arrivals.jsonl"


class Arrivals:
    """HTTP と WebSocket の要求を、中身を処理する前に1行ずつ記録する。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope["path"] != "/ready":
            query = scope["query_string"].decode("latin-1")
            line = {"kind": scope["type"], "path": scope["path"] + (f"?{query}" if query else "")}
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")
        await self.app(scope, receive, send)


def read(word: str) -> list:
    try:
        with open(LOG, encoding="utf-8") as f:
            return [r for r in map(json.loads, f) if word in r["path"]]
    except FileNotFoundError:
        return []


if __name__ == "__main__":
    print(json.dumps({"arrivals": read(sys.argv[1])}))
