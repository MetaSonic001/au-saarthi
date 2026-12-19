"""Assemble the live AU Saarthi demo: screencast frames at their real timing, intro/outro cards, captions, voice-over."""
import json, os, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUTDIR = sys.argv[1]
FF = "C:/ProgramData/chocolatey/bin/ffmpeg.exe"
INTRO, OUTRO = 9.0, 10.0
FW, FH = 1600, 900
PUR, PUR2, ORG = (43, 18, 66), (78, 36, 112), (247, 148, 29)
F = lambda s, b=True: ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf" if b else "C:/Windows/Fonts/arial.ttf", s)
os.makedirs(os.path.join(HERE, "build"), exist_ok=True)
B = lambda n: os.path.join(HERE, "build", n)

tl = json.load(open(os.path.join(HERE, "timeline.json")))
N = json.load(open(os.path.join(HERE, "narration.json"), encoding="utf-8"))


def card(path, title, lines):
    im = Image.new("RGB", (FW, FH), PUR)
    d = ImageDraw.Draw(im)
    for y in range(FH):
        t = y / FH
        d.line([(0, y), (FW, y)], fill=tuple(int(PUR[k] * (1 - t) + PUR2[k] * t) for k in range(3)))
    d.ellipse((FW - 380, -340, FW + 340, 260), outline=ORG, width=22)
    d.rounded_rectangle((120, 250, 120 + 200, 250 + 46), 23, fill=ORG)
    d.text((220, 273), "AU SAARTHI", font=F(21), fill=PUR, anchor="mm")
    d.text((120, 330), title, font=F(64), fill="white")
    y = 440
    for txt, size, col in lines:
        d.text((120, y), txt, font=F(size, False), fill=col)
        y += size + 22
    im.save(path, quality=95)


card(B("intro.jpg"), "Live demo", [("Recorded live on www.au.bank.in, then the admin console, 18 December 2026", 30, "white"),
                                   ("Real widget, real answers from our Saarthi API; nothing staged or edited", 26, (215, 200, 235)),
                                   ("Team Enigma Trio · Susan Fernandes · Shaun Mendes · Sharian Dabre", 26, (215, 200, 235))])
card(B("outro.jpg"), "Thank you", [("Grounded answers, with the exact source, and one honest next step", 30, "white"),
                                   ("Team Enigma Trio · Susan Fernandes · Shaun Mendes · Sharian Dabre", 26, (215, 200, 235))])

# ---- frames with their real durations ----
lines = [f"file '{B('intro.jpg')}'", f"duration {INTRO}"]
segs, cur = [], []
for ts, p in tl["frames"]:
    if p == "END":
        for k, (t, q) in enumerate(cur):
            nxt = cur[k + 1][0] if k + 1 < len(cur) else ts
            lines += [f"file '{q}'", f"duration {max(nxt - t, 0.001):.4f}"]
        segs.append(cur[-1][0] - cur[0][0] + (ts - cur[-1][0]))
        cur = []
    else:
        cur.append((ts, p))
lines += [f"file '{B('outro.jpg')}'", f"duration {OUTRO}", f"file '{B('outro.jpg')}'"]
open(B("frames.txt"), "w").write("\n".join(l.replace("\\", "/") for l in lines))
total = INTRO + sum(segs) + OUTRO
live_end = INTRO + sum(segs)
print("total", round(total, 1))

# ---- captions (1920x1080 overlays) ----
caps = []
for i, n in enumerate(N):
    if not n["cap"]:
        continue
    start = max(n["t"], INTRO) if i else INTRO
    end = min((N[i + 1]["t"] if i + 1 < len(N) else live_end), live_end)
    if i == 0:
        continue  # the intro card already says it
    im = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = d.textlength(n["cap"], font=F(34)) + 64
    d.rounded_rectangle((60, 960, 60 + w, 1032), 22, fill=(43, 18, 66, 235))
    d.rounded_rectangle((60, 960, 76, 1032), 8, fill=ORG)
    d.text((60 + 36, 996), n["cap"], font=F(34), fill="white", anchor="lm")
    p = B(f"cap{i:02d}.png")
    im.save(p)
    caps.append((p, start + 0.2, end - 0.1))
def make_badge(path, text):
    badge = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    d = ImageDraw.Draw(badge)
    w = d.textlength(text, font=F(22)) + 76
    d.rounded_rectangle((60, 900, 60 + w, 944), 22, fill=(20, 20, 20, 170))
    d.ellipse((78, 914, 94, 930), fill=(230, 40, 40))
    d.text((108, 922), text, font=F(22), fill="white", anchor="lm")
    badge.save(path)


make_badge(B("badge.png"), "LIVE · www.au.bank.in")
make_badge(B("badge2.png"), "LIVE · Saarthi admin console")
admin_t = json.load(open(os.path.join(HERE, "segs.json")))["segs"][-1]

inputs = ["-f", "concat", "-safe", "0", "-i", B("frames.txt"), "-loop", "1", "-i", B("badge.png"), "-loop", "1", "-i", B("badge2.png")]
for p, _, _ in caps:
    inputs += ["-loop", "1", "-i", p]
fc = f"[0:v]scale=1920:1080:flags=lanczos,fps=30,format=yuv420p[v0];"
fc += f"[v0][1:v]overlay=0:0:enable='between(t,{INTRO},{admin_t:.2f})'[vb];"
fc += f"[vb][2:v]overlay=0:0:enable='between(t,{admin_t:.2f},{live_end:.2f})'[v1];"
last = "v1"
for k, (_, a, b) in enumerate(caps):
    fc += f"[{last}][{k + 3}:v]overlay=0:0:enable='between(t,{a:.2f},{b:.2f})'[c{k}];"
    last = f"c{k}"
fc = fc.rstrip(";")
silent = os.path.join(OUTDIR, "Au-saarthi-enigma-trio-live-demo-no-voice.mp4")
subprocess.run([FF, "-y", "-loglevel", "error", *inputs, "-filter_complex", fc, "-map", f"[{last}]", "-t", f"{total:.2f}",
                "-c:v", "libx264", "-preset", "slow", "-crf", "19", "-r", "30", "-movflags", "+faststart", silent], check=True)

# ---- voice-over ----
ai, mix = [], []
for i, n in enumerate(N):
    ai += ["-i", os.path.join(HERE, "tts", f"n{i:02d}.mp3")]
    ms = int(n["t"] * 1000)
    mix.append(f"[{i + 1}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
afc = ";".join(mix) + ";" + "".join(f"[a{i}]" for i in range(len(N))) + f"amix=inputs={len(N)}:normalize=0,apad,atrim=0:{total:.2f},loudnorm=I=-16:TP=-1.5:LRA=11,aformat=channel_layouts=stereo[a]"
voiced = os.path.join(OUTDIR, "Au-saarthi-enigma-trio-live-demo.mp4")
subprocess.run([FF, "-y", "-loglevel", "error", "-i", silent, *ai, "-filter_complex", afc, "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest", "-movflags", "+faststart", voiced], check=True)


def ts(x, sep=","):
    h, r = divmod(x, 3600); m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}{sep}{int(round((s % 1) * 1000)):03d}"


# ---- SRT + script for a human voice-over ----
srt, md = [], ["# AU Saarthi live demo: voice-over script", "",
               "Read each line when the timer reaches its start time; each one should finish before the next starts.",
               "Record over `Au-saarthi-enigma-trio-live-demo-no-voice.mp4`. The AI-voiced version shows the pacing.", "",
               "| Start | Ends by | On screen | Say |", "| --- | --- | --- | --- |"]
for i, n in enumerate(N):
    d = float(subprocess.check_output(["C:/ProgramData/chocolatey/bin/ffprobe.exe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", os.path.join(HERE, "tts", f"n{i:02d}.mp3")]))
    nxt = N[i + 1]["t"] if i + 1 < len(N) else total
    srt.append(f"{i + 1}\n{ts(n['t'])} --> {ts(n['t'] + d)}\n{n['text']}\n")
    md.append(f"| {ts(n['t'], '.')[3:8]} | {ts(nxt - 0.2, '.')[3:8]} | {n['cap'] or 'Thank-you card'} | {n['text']} |")
open(os.path.join(OUTDIR, "Au-saarthi-enigma-trio-live-demo.srt"), "w", encoding="utf-8").write("\n".join(srt))
open(os.path.join(OUTDIR, "Au-saarthi-live-demo-voiceover-script.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
print("done")
