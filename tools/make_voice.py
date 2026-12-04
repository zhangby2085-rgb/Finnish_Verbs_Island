"""Built-in Finnish voice clips for 芬兰语动词闯关岛.

Every Finnish word and phrase the app can speak is synthesised with Microsoft Edge Neural TTS
(default voice: fi-FI-NooraNeural, a clear, friendly native Finnish female voice), trimmed of
excess leading/trailing silence, encoded as Ogg Opus (48 kbit/s, 24 kHz mono), and stored as
app/src/main/assets/fi/<sha1(text)[:12]>.ogg.

The texts come from app/src/main/java/com/finnishkids/verbisland/VerbData.kt:
  the 6 pronouns, every infinitive, "Pronoun form" (Minä puhun) and "Pronoun neg stem"
  (Minä en puhu) for every verb, and the strings in object Phrases.

Rerun after changing the verb list (only new texts are synthesised; pass --force to regenerate all):

    ..\\..\\.devenv\\Scripts\\python.exe tools\\make_voice.py
    ..\\..\\.devenv\\Scripts\\python.exe tools\\make_voice.py --force --voice fi-FI-NooraNeural --rate -8%

Needs edge-tts and ffmpeg on PATH.
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
DATA = os.path.join(PROJECT, 'app', 'src', 'main', 'java', 'com', 'finnishkids', 'verbisland', 'VerbData.kt')
CLIPS = os.path.join(PROJECT, 'app', 'src', 'main', 'assets', 'fi')
MANIFEST = os.path.join(HERE, '.voice_manifest.json')

PRONOUNS = [('Minä', 'en'), ('Sinä', 'et'), ('Hän', 'ei'), ('Me', 'emme'), ('Te', 'ette'), ('He', 'eivät')]


def texts():
    src = open(DATA, encoding='utf-8').read()
    verbs = re.findall(r'\bv\(\s*(\d)\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"', src)
    if len(verbs) != 65:
        sys.exit(f'expected 65 verbs in VerbData.kt, found {len(verbs)}')
    out = [p for p, _ in PRONOUNS]
    for _stage, inf, _cn, forms in verbs:
        forms = forms.split()
        assert len(forms) == 6, inf
        neg_stem = forms[0][:-1]
        out.append(inf)
        for (p, neg), f in zip(PRONOUNS, forms):
            out.append(f'{p} {f}')
            out.append(f'{p} {neg} {neg_stem}')
    block = src[src.index('object Phrases'):]
    block = block[:block.index('\n}')]
    out += re.findall(r'const val \w+ = "([^"]+)"', block)
    seen, uniq = set(), []
    for t in out:
        t = t.strip()
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def clip_name(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12] + '.ogg'


def encode(mp3, ogg):
    # Trim excess Edge TTS dead silence without clipping soft Finnish consonants,
    # keep 80 ms lead-in (prevents phone speaker wake-up cut) + 120 ms tail,
    # encode as 48 kbit/s 24 kHz mono Opus for crisp, artifact-free speech.
    af = (
        'silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.02,'
        'areverse,'
        'silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.04,'
        'areverse,'
        'adelay=80:all=1,'
        'apad=pad_dur=0.12'
    )
    tmp_ogg = ogg + '.tmp.ogg'
    try:
        subprocess.run(
            ['ffmpeg', '-y', '-loglevel', 'error', '-i', mp3, '-af', af,
             '-ar', '24000', '-ac', '1', '-c:a', 'libopus', '-b:a', '48k', tmp_ogg],
            check=True,
        )
        os.replace(tmp_ogg, ogg)
    finally:
        if os.path.exists(mp3):
            os.remove(mp3)
        if os.path.exists(tmp_ogg):
            os.remove(tmp_ogg)


async def synth_one(sem, pool, idx, total, text, voice, rate, tmp_dir, done_counter, manifest, spec):
    import edge_tts

    name = clip_name(text)
    mp3 = os.path.join(tmp_dir, f'{idx}.mp3')
    ogg = os.path.join(CLIPS, name)
    loop = asyncio.get_running_loop()

    async with sem:
        last_err = None
        for attempt in range(8):
            try:
                await edge_tts.Communicate(text, voice, rate=rate).save(mp3)
                if os.path.exists(mp3) and os.path.getsize(mp3) > 256:
                    break
                raise RuntimeError('empty audio returned')
            except Exception as e:
                last_err = e
                if os.path.exists(mp3):
                    os.remove(mp3)
                await asyncio.sleep(min(15.0, 1.0 * (1.8 ** attempt)))
        else:
            raise RuntimeError(f'failed to synthesise {text!r}: {last_err}')
        await asyncio.sleep(0.08)

    await loop.run_in_executor(pool, encode, mp3, ogg)
    manifest[name] = spec
    done_counter[0] += 1
    if done_counter[0] % 50 == 0 or done_counter[0] == total:
        with open(MANIFEST, 'w', encoding='utf-8') as f:
            json.dump(manifest, f)
        print(f'  {done_counter[0]}/{total}', flush=True)


async def synth_all(todo, voice, rate, jobs, manifest, spec):
    sem = asyncio.Semaphore(jobs)
    tmp_dir = tempfile.mkdtemp(prefix='fi_voice_')
    done_counter = [0]
    try:
        with ThreadPoolExecutor(max_workers=min(8, jobs)) as pool:
            tasks = [
                synth_one(sem, pool, i, len(todo), t, voice, rate, tmp_dir, done_counter, manifest, spec)
                for i, t in enumerate(todo)
            ]
            await asyncio.gather(*tasks)
    finally:
        with open(MANIFEST, 'w', encoding='utf-8') as f:
            json.dump(manifest, f)
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--voice', default='fi-FI-NooraNeural',
                    help='Edge Neural Finnish voice (default: fi-FI-NooraNeural; also fi-FI-HarriNeural)')
    ap.add_argument('--rate', default='-8%',
                    help='Speech rate adjustment for Edge TTS (default: -8%%, clear for kids)')
    ap.add_argument('--jobs', type=int, default=4, help='Concurrent synthesis requests (default: 4)')
    ap.add_argument('--force', action='store_true', help='Regenerate all clips even if manifest matches')
    a = ap.parse_args()

    spec = f'{a.voice}@{a.rate}'
    manifest = {}
    if not a.force and os.path.exists(MANIFEST):
        try:
            manifest = json.load(open(MANIFEST, encoding='utf-8'))
        except Exception:
            manifest = {}

    all_texts = texts()
    os.makedirs(CLIPS, exist_ok=True)
    todo = [
        t for t in all_texts
        if a.force
        or manifest.get(clip_name(t)) != spec
        or not os.path.exists(os.path.join(CLIPS, clip_name(t)))
    ]
    print(f'{len(all_texts)} texts, {len(todo)} to synthesise ({spec}, jobs={a.jobs})', flush=True)
    if todo:
        asyncio.run(synth_all(todo, a.voice, a.rate, a.jobs, manifest, spec))

    keep = {clip_name(t) for t in all_texts}
    gone = [f for f in os.listdir(CLIPS) if f.endswith('.ogg') and f not in keep]
    for f in gone:
        os.remove(os.path.join(CLIPS, f))
    manifest = {k: v for k, v in manifest.items() if k in keep}
    with open(MANIFEST, 'w', encoding='utf-8') as f:
        json.dump(manifest, f)
    size = sum(os.path.getsize(os.path.join(CLIPS, f)) for f in keep)
    print(f'done: {len(keep)} clips, {size / 1e6:.2f} MB, removed {len(gone)} unused', flush=True)


if __name__ == '__main__':
    sys.exit(main())
