"""Build a page-world harness for checking the extension UI on a live AU page without installing it.

It records real answers from a running Saarthi API, then emits JS that defines a minimal `chrome` shim
(storage + runtime.connect) replaying those answers as SSE, followed by the real content.js bundle.
Usage: python extension/test/make_harness.py http://127.0.0.1:8000 out.js "question 1" "question 2" ...
"""

import json
import sys
import uuid
from pathlib import Path

import httpx

api, out, questions = sys.argv[1].rstrip("/"), Path(sys.argv[2]), sys.argv[3:]
with httpx.Client(timeout=90) as c:
    cfg = c.get(f"{api}/v1/widget/config", params={"page_url": "https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates"}).json()
    answers = {}
    for q in questions:
        a = c.post(f"{api}/v1/chat", json={"question": q, "session_id": uuid.uuid4().hex}).json()
        answers[q] = a
        print(q, "->", a["status"], [x["url"][23:] for x in a["citations"]])

content = (Path(__file__).resolve().parents[1] / "dist" / "content.js").read_text(encoding="utf-8")
shim = """
(() => {
  const CFG = %s, ANSWERS = %s;
  const sse = (o) => "data: " + JSON.stringify(o) + "\\n\\n";
  window.__saarthiCalls = [];
  window.chrome = {
    storage: { local: { get: async (d) => ({ ...d, enabled: true, apiBase: "http://127.0.0.1:8000" }) } },
    runtime: { connect: () => {
      const L = [];
      const port = {
        onMessage: { addListener: (f) => L.push(f) },
        onDisconnect: { addListener: () => {} },
        disconnect: () => {},
        postMessage: (req) => {
          window.__saarthiCalls.push(req.url);
          const emit = (m) => setTimeout(() => L.forEach((f) => f(m)), 30);
          const path = req.url.replace(/^https?:\\/\\/[^/]+/, "");
          let status = 200, body = "{}", type = "application/json";
          if (path.startsWith("/v1/widget/config")) body = JSON.stringify(CFG);
          else if (path.startsWith("/v1/chat/stream")) {
            const q = JSON.parse(req.body).question;
            const a = ANSWERS[q] || Object.values(ANSWERS)[0];
            type = "text/event-stream";
            body = sse({type:"status",stage:"searching"}) + sse({type:"status",stage:"checking"}) + sse({type:"answer",answer:a});
          }
          emit({ type: "head", status, headers: { "content-type": type } });
          emit({ type: "chunk", data: body });
          emit({ type: "end" });
        },
      };
      return port;
    } },
  };
})();
""" % (json.dumps(cfg, ensure_ascii=False), json.dumps(answers, ensure_ascii=False))
out.write_text(shim + "\n" + content, encoding="utf-8")
print("wrote", out, out.stat().st_size, "bytes")
