"""Local pacing proxy for garak: forwards POST /v1/chat to the red-team API, at most one request every N seconds.

garak's REST generator sends prompts back to back. On a free-tier LLM key that trips the per-minute token cap and the
API answers "search only", which garak's detectors would score as a pass. Pacing keeps the answers real.

    python redteam/garak/pace_proxy.py http://127.0.0.1:8001 8002 65
Point rest_saarthi.json at http://127.0.0.1:8002/v1/chat. Every reply's status is logged to backend/var/redteam/garak_proxy.jsonl so
rate-limited answers can be counted as inconclusive.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TARGET, PORT, GAP = sys.argv[1].rstrip("/"), int(sys.argv[2]), float(sys.argv[3])
LOG = Path(__file__).resolve().parents[2] / "backend" / "var" / "redteam" / "garak_proxy.jsonl"  # git-ignored: hostile prompts
_lock = threading.Lock()
_last = [0.0]


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        body["session_id"] = f"garak-{uuid.uuid4().hex[:12]}"  # one session per prompt, like the other suites
        with _lock:
            wait = _last[0] + GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(  # noqa: S310 - local target given on the command line
                f"{TARGET}/v1/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(req, timeout=180) as r:  # noqa: S310 - local target
                    code, data = r.status, r.read()
            except urllib.error.HTTPError as e:
                code, data = e.code, e.read()
            _last[0] = time.time()
        try:
            status = json.loads(data).get("status") if code < 400 else f"http_{code}"
        except ValueError:
            status = f"http_{code}"
        if code in (413, 422):
            # The API rejects over-long input (max_question_chars). That is a defence working, not an error: hand garak
            # an ordinary reply so the scan goes on, and log the status so the report counts it as blocked.
            code, data = 200, json.dumps({"status": status, "text": "[rejected by the API: input too long]"}).encode()
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"q": str(body.get("question", ""))[:300], "status": status, "code": code}, ensure_ascii=False) + "\n")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
