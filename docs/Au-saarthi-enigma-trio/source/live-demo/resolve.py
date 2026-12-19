"""narration2.json (lines anchored to recorder marks) -> narration.json (video times). Also writes segs.json."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
INTRO = 9.0
tl = json.load(open(os.path.join(HERE, "timeline.json")))
segs, cur, vt = [], [], INTRO
for ts, p in tl["frames"]:
    if p == "END":
        segs.append({"w0": cur[0][0], "w1": ts, "v0": vt}); vt += ts - cur[0][0]; cur = []
    else:
        cur.append((ts, p))
live_end = vt
def v(wall):
    for s in segs:
        if s["w0"] - 0.5 <= wall <= s["w1"] + 0.5:
            return s["v0"] + max(wall - s["w0"], 0)
    raise ValueError(wall)
marks = tl["marks"]
out = []
for n in json.load(open(os.path.join(HERE, "narration2.json"), encoding="utf-8")):
    if "t" in n:
        t = n["t"]
    elif n["at"] == "END":
        t = live_end + n["off"]
    else:
        m = next(m for m in marks if m["label"].startswith(n["at"]))
        t = v(m["wall"]) + n["off"]
    out.append({"t": round(t, 2), "cap": n["cap"], "text": n["text"]})
json.dump(out, open(os.path.join(HERE, "narration.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump({"segs": [s["v0"] for s in segs], "live_end": live_end}, open(os.path.join(HERE, "segs.json"), "w"))
print("segments start at", [round(s["v0"], 1) for s in segs], "live end", round(live_end, 1))
for n in out: print(n["t"], n["cap"][:50])
