"""Small CDP helper: launch Edge with the Saarthi extension, attach to the page tab."""
import asyncio, base64, json, os, subprocess, tempfile, time, urllib.request
import websockets

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
HERE = os.path.dirname(os.path.abspath(__file__))
EXT = os.path.join(HERE, "ext2")


class Tab:
    def __init__(self, ws):
        self.ws, self.n, self.events, self.waiters = ws, 0, asyncio.Queue(), {}
        self.reader = asyncio.ensure_future(self._read())
        self.on_event = None

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.waiters:
                self.waiters.pop(msg["id"]).set_result(msg)
            elif self.on_event:
                await self.on_event(msg)

    async def cmd(self, method, **params):
        self.n += 1
        fut = asyncio.get_event_loop().create_future()
        self.waiters[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        msg = await fut
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg.get("result", {})

    async def js(self, expr):
        r = await self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r.get("result", {}).get("value")

    async def wait(self, expr, timeout=45.0):
        t = time.time()
        while time.time() - t < timeout:
            try:
                if await self.js(expr):
                    return True
            except RuntimeError:
                pass
            await asyncio.sleep(0.1)
        return False

    async def shot(self, path):
        r = await self.cmd("Page.captureScreenshot", format="png")
        open(path, "wb").write(base64.b64decode(r["data"]))


def launch(port=9344, w=1440, h=900):
    prof = tempfile.mkdtemp(prefix="edge-live-")
    proc = subprocess.Popen([EDGE, f"--remote-debugging-port={port}", f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", f"--load-extension={EXT}", f"--disable-extensions-except={EXT}",
                             f"--window-size={w},{h}", "--window-position=0,0", "--hide-scrollbars",
                             "--disable-features=msEdgeSidebarV2,msUndersideButton,EdgeCollections", "--force-device-scale-factor=1",
                             "about:blank"])
    for _ in range(100):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
            page = next(t for t in tabs if t["type"] == "page")
            return proc, page
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("edge did not start")
