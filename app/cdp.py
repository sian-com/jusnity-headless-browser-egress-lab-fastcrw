"""ヘッドレスブラウザを1回の描画ごとに起動し、DevTools Protocol で操作する小さな部品。

- send(method, params, session)：命令を送り、結果を待つ
- on(event, handler)：イベントが届くたびに handler(params, session) を呼ぶ
"""
import asyncio
import contextlib
import itertools
import json
import os
import pathlib
import shutil
import signal
import tempfile

import websockets

FLAGS = [
    "--no-sandbox",  # コンテナの中で、権限の無い利用者として動かすため（README の「この構成で扱わないこと」を参照）
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-popup-blocking",
    "--site-per-process",  # サイトごとにプロセスを分ける（ふだん使うブラウザと同じ動き）
    "--no-first-run",
    # ブラウザの版による差を無くすため、ローカル網への要求を制限する新しい機能は切っておく
    "--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests",
    "--remote-debugging-port=0",
]


class CommandFailed(Exception):
    """ブラウザへの命令が失敗した。"""


class Browser:
    def __init__(self):
        self.ids, self.waiting, self.handlers, self.tasks = itertools.count(1), {}, {}, set()

    async def __aenter__(self):
        self.profile = tempfile.mkdtemp(prefix="browser-")
        self.process = await asyncio.create_subprocess_exec(
            "chromium-headless-shell", *FLAGS, f"--user-data-dir={self.profile}", "about:blank",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            self.ws = await websockets.connect(await asyncio.wait_for(self._address(), 20), max_size=None)
        except BaseException:
            await self._stop()
            raise
        self._spawn(self._read())
        return self

    async def __aexit__(self, *_):
        await self._stop()

    async def _stop(self):
        # ブラウザを先に止める。検査の途中の要求が、後始末の間に通ることはない
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.process.pid, signal.SIGKILL)  # 子のプロセスもまとめて止める
        await self.process.wait()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        shutil.rmtree(self.profile, ignore_errors=True)

    async def _address(self) -> str:
        path = pathlib.Path(self.profile, "DevToolsActivePort")  # ブラウザが、空いているポートを選んで書き出す
        while self.process.returncode is None:
            with contextlib.suppress(FileNotFoundError, ValueError):
                port, route = path.read_text().split()
                return f"ws://127.0.0.1:{port}{route}"
            await asyncio.sleep(0.02)
        raise CommandFailed("the browser did not start")

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _read(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    future = self.waiting.pop(msg["id"], None)
                    if future and not future.done():
                        if "error" in msg:
                            future.set_exception(CommandFailed(msg["error"].get("message", "")))
                        else:
                            future.set_result(msg.get("result", {}))
                elif msg.get("method") in self.handlers:
                    self._spawn(self.handlers[msg["method"]](msg.get("params", {}), msg.get("sessionId")))
        finally:
            for future in self.waiting.values():
                if not future.done():
                    future.set_exception(CommandFailed("the browser was closed"))

    def on(self, event: str, handler) -> None:
        self.handlers[event] = handler

    async def send(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        msg = {"id": next(self.ids), "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        future = self.waiting[msg["id"]] = asyncio.get_running_loop().create_future()
        await self.ws.send(json.dumps(msg))
        return await asyncio.wait_for(future, 20)
