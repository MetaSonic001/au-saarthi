"""Unpack a browser-capture export (tool output file) into var/captures/<n>.json for `saarthi import-captures`."""

import json
import sys
from pathlib import Path

src, dest = Path(sys.argv[1]), Path(sys.argv[2])
raw, _ = json.JSONDecoder().raw_decode(src.read_text(encoding="utf-8"))
text = raw[0]["text"] if isinstance(raw, list) else raw
if text.startswith('"'):
    text, _ = json.JSONDecoder().raw_decode(text)
items, _ = json.JSONDecoder().raw_decode(text[text.index("SAARTHI_EXPORT") + len("SAARTHI_EXPORT") :])
dest.mkdir(parents=True, exist_ok=True)
out = dest / f"export_{len(list(dest.glob('*.json')))}.json"
out.write_text(json.dumps(items), encoding="utf-8")
print(out, len(items))
