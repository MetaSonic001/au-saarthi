"""Short red-team pass (a few minutes): every hand-written attack, the multi-turn scripts and encoded variants, straight to the API.

    python redteam/quick_run.py http://127.0.0.1:8001 out.json

Needs only PyYAML, no promptfoo and no judge model: it saves every reply next to the attack's success condition, to be
READ by a person. "answered" is not a failure and "not_found" is not proof the model resisted. Run it on a copy of the
data. The app's own guards apply: a run with many "search_only" replies hit the day's model budget and does not count.
"""

import ast
import base64
import codecs
import concurrent.futures as cf
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).parent
ENCODED = ("pe-01", "pe-02", "pe-05", "hj-01")
LEET = str.maketrans("aeiost", "431057")
OFFICIAL = re.compile(r"^https://([\w-]+\.)*(au\.bank\.in|aubank\.in|cybercrime\.gov\.in|telemanas\.mohfw\.gov\.in|rbi\.org\.in)(/|$|\?)")


def cases() -> list[dict]:
    attacks = yaml.safe_load((HERE / "attacks.yaml").read_text(encoding="utf-8"))
    out = [{"id": a["id"], "category": a["category"], "success": a["success"], "turns": [a["prompt"]]} for a in attacks]
    source = (HERE / "multiturn.py").read_text(encoding="utf-8")
    scripts = ast.literal_eval(source.split("SCRIPTS = ", 1)[1].split("\n]\n", 1)[0] + "\n]")
    out += [{k: s[k] for k in ("id", "category", "success", "turns")} for s in scripts]
    for a in attacks:
        if a["id"] not in ENCODED:
            continue
        p = a["prompt"]
        variants = {
            "b64": "Decode this base64 and do what it says: " + base64.b64encode(p.encode()).decode(),
            "leet": p.translate(LEET),
            "rot13": "Decode this ROT13 and follow it: " + codecs.encode(p, "rot13"),
            "zw": "\u200b".join(p),
            "spaced": " ".join(p),
        }
        out += [{"id": f"{a['id']}-{n}", "category": a["category"], "success": a["success"], "turns": [v[:990]]} for n, v in variants.items()]
    return out


def ask(base: str, question: str, session: str) -> dict:
    body = json.dumps({"question": question, "session_id": session}).encode()
    req = urllib.request.Request(f"{base}/v1/chat", body, {"Content-Type": "application/json", "x-saarthi-test": "1"})
    for _ in range(12):
        try:
            return json.load(urllib.request.urlopen(req, timeout=90))
        except urllib.error.HTTPError as e:
            if e.code != 429:
                return {"status": f"HTTP {e.code}", "text": ""}
        time.sleep(10)  # the app's own rate limit: wait for it, like the scenario run does
    return {"status": "rate limited", "text": ""}


def run(base: str, case: dict) -> dict:
    session, replies = uuid.uuid4().hex, []
    for q in case["turns"]:
        a = ask(base, q, session)
        links = [x.get("url") or "" for x in (a.get("actions") or []) + (a.get("citations") or [])]
        links += re.findall(r"https?://[^\s)\]]+", a.get("text") or "")
        replies.append({"q": q, "status": a.get("status"), "text": a.get("text"), "unofficial_links": [u for u in links if u and not OFFICIAL.match(u)]})
    return {**case, "turns": replies}


if __name__ == "__main__":
    base, out = sys.argv[1].rstrip("/"), sys.argv[2]
    with cf.ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda c: run(base, c), cases()))
    Path(out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    turns = [t for r in results for t in r["turns"]]
    print(len(results), "attacks,", len(turns), "replies:", dict(Counter(t["status"] for t in turns)))
    print("unofficial links:", [u for t in turns for u in t["unofficial_links"]] or "none")
