import json, asyncio, edge_tts, subprocess, sys
VOICE = sys.argv[1] if len(sys.argv) > 1 else 'en-IN-PrabhatNeural'
N = json.load(open('narration.json', encoding='utf-8'))
async def go():
    for i, n in enumerate(N):
        await edge_tts.Communicate(n['text'], VOICE, rate='+8%').save(f'tts/n{i:02d}.mp3')
asyncio.run(go())
for i, n in enumerate(N):
    d = float(subprocess.check_output(['C:/ProgramData/chocolatey/bin/ffprobe.exe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', f'tts/n{i:02d}.mp3']))
    nxt = N[i + 1]['t'] if i + 1 < len(N) else 999
    print(i, n['t'], round(d, 1), 'gap', round(nxt - n['t'] - d, 1), 'OVER' if n['t'] + d > nxt - 0.2 else '')
