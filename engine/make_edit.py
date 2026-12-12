#!/usr/bin/env python3
"""
One customer order -> one finished edit.

  python3 engine/make_edit.py --style "<what the customer typed>" --song song.mp3 [--text "<exactly what the customer typed>"] [--text-style normal]
                              [--notes "make it 10 seconds"] [--type overlay] [--out out/x.mp4] [--fetch-minutes 4]

1. plan   beat-locked plan for the whole song (or the length asked for in the notes box), engine/plan.js
2. gather fresh Pinterest GIFs for exactly what the customer typed, on the spot, into this order's own
          folder (work/<order>/), auto-vetted. Nothing is kept: the folder is deleted after the render.
          (looksism = pretty boy + chad + stacy)
3. render engine/render.py: overlay edit, customer text, QA (frame count + every cut on the beat)
"""
import argparse, json, os, re, shutil, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(ROOT, 'engine')
MIN_CLIPS = 7   # different GIFs the cutting step needs (a clip never comes back within 6 shots)
VIDEO_EXT = ('.gif', '.mp4', '.webm', '.mov', '.m4v')


def slug(s):
    return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')


def step(msg):
    print(f'\n== {msg}', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--style', required=True, help='EDIT STYLE as the customer typed it')
    ap.add_argument('--song', required=True)
    ap.add_argument('--text', default='')
    ap.add_argument('--text-style', default='normal')
    ap.add_argument('--notes', default='')
    ap.add_argument('--type', default=None, help='edit type (default overlay; muse for a single named person)')
    ap.add_argument('--out', default=None)
    ap.add_argument('--fetch-minutes', type=float, default=3, help='Pinterest search time budget per style')
    ap.add_argument('--keep-clips', action='store_true', help='keep work/<order>/ (debugging)')
    ap.add_argument('--inspo', default=None, help='an inspiration edit (video file) to take pace and overlays from')
    ap.add_argument('--seed', default=str(int(time.time()) % 100000))
    a = ap.parse_args()
    os.chdir(ROOT)

    sys.path.insert(0, ENGINE)
    import order as O
    style = re.sub(r'\s+', ' ', a.style.strip())
    q = O.check_style(style)
    notes = O.read_notes(a.notes)
    q = q or notes['question']
    if q:
        print('QUESTION: ' + q, flush=True)
        sys.exit(4)
    seconds = notes['seconds']
    if notes['overlays'] == 'heavy' and notes['type'] == 'montage':
        print('QUESTION: Your notes ask for lots of overlays and also no overlay cards. Which one do you want? '
              'For example “lots of overlays” or “no overlay cards”.', flush=True)
        sys.exit(4)
    inspo = {}
    if a.inspo:
        r = subprocess.run([sys.executable, os.path.join(ENGINE, 'inspo.py'), a.inspo], capture_output=True, text=True)
        if r.returncode:
            print('QUESTION: I couldn’t read the inspiration edit you added. Can you upload it again as an mp4 video?', flush=True)
            sys.exit(4)
        inspo = json.loads(r.stdout.strip().splitlines()[-1])
        step(f'inspiration edit: {inspo["bpm"]} BPM, {inspo["cuts_per_beat"]} cuts a beat, cards {inspo["cards"]}'
             + (f' -> {inspo["type"]} pace' if inspo['type'] else '') + f', overlays {inspo["overlays"]}')
    tag = time.strftime('%Y%m%d_%H%M%S') + '_' + slug(style)
    out = a.out or os.path.join('out', 'orders', tag + '.mp4')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    plan_path = os.path.join('plans', tag + '.json')
    os.makedirs('plans', exist_ok=True)

    categories = {'pretty boy', 'chad', 'stacy', 'looksism', 'prettyboy', 'pretty boys', 'chads', 'stacys'}
    etype = a.type or notes['type'] or inspo.get('type') or ('overlay' if style.lower() in categories else 'muse')
    # overlays: the notes win (the customer asked). An inspiration edit with no cards turns cards off;
    # otherwise the tempo rule decides (cards only at >= 115 BPM), so an inspiration never forces
    # cards onto a slow song.
    overlays = notes['overlays'] or ('none' if inspo.get('overlays') == 'none' else None)

    step(f'1/3 plan: style "{style}", edit type {etype}, '
         + (f'{seconds:g}s (from notes)' if seconds else 'whole song') + (f', text "{a.text}"' if a.text else ', no text'))
    cmd = ['node', os.path.join(ENGINE, 'plan.js'), '--audio', a.song, '--category', style, '--type', etype,
           '--seed', a.seed, '--out', plan_path, '--text-style', a.text_style]
    if a.text.strip():
        cmd += ['--text', a.text]
    if seconds:
        cmd += ['--seconds', str(seconds)]
    if notes['transition']:
        cmd += ['--transition', notes['transition']]
    if overlays and etype != 'montage':
        cmd += ['--overlays', overlays]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        err = (r.stderr.strip().splitlines() or ['?'])[-1]
        if 'No valid keywords' in err:
            print('QUESTION: ' + O.check_style('') , flush=True)
        elif 'Track too short' in err or 'no beat' in err:
            print('QUESTION: I couldn’t find a beat in that song. Can you import a different song, one with a clear beat?', flush=True)
        else:
            print('QUESTION: I couldn’t read that song file. Can you import it again as an MP3 or WAV?', flush=True)
        sys.exit(4)
    print(r.stdout.strip())
    plan = json.load(open(plan_path))
    shots = plan['clip_count']

    step(f'2/3 clips: {shots} shots, gathering Pinterest GIFs for "{style}" now')
    work = os.path.join(ROOT, 'work', tag)
    try:
        for kw in plan['keywords']:
            print(f'   "{kw}":', flush=True)
            # own process: the face + text detectors it loads are freed before the render starts
            dest = os.path.join(work, slug(kw))
            subprocess.run([sys.executable, '-u', os.path.join(ENGINE, 'fetch_pinterest.py'), '--request', kw,
                            '--dest', dest, '--count', str(shots), '--scan', '150' if shots <= 60 else '300',
                            '--minutes', str(a.fetch_minutes)])
            n = len([f for f in os.listdir(dest) if f.endswith('.gif')]) if os.path.isdir(dest) else 0
            if n < shots:   # a different GIF for every shot (no repeats) when Pinterest has enough: search deeper once
                print(f'   {n} usable for {shots} shots, searching deeper so no clip repeats', flush=True)
                subprocess.run([sys.executable, '-u', os.path.join(ENGINE, 'fetch_pinterest.py'), '--request', kw,
                                '--dest', dest, '--count', str(shots), '--scan', '600',
                                '--minutes', str(a.fetch_minutes * 2)])
                n = len([f for f in os.listdir(dest) if f.endswith('.gif')]) if os.path.isdir(dest) else 0
            if 0 < n < MIN_CLIPS:
                print(f'QUESTION: I only found {n} usable Pinterest GIFs for “{kw}”, and an edit needs at least {MIN_CLIPS}. '
                      f'Can you give an example for me of another way to search for them, like their full name?', flush=True)
                sys.exit(4)
            if n == 0:
                print(f'QUESTION: I couldn’t find usable Pinterest GIFs for “{kw}”. Can you check the spelling, '
                      f'or give an example for me of who you mean (their full name)?', flush=True)
                sys.exit(4)

        step('3/3 render')
        r = subprocess.run([sys.executable, os.path.join(ENGINE, 'render.py'), '--plan', plan_path, '--out', out,
                            '--clips', work])
        if r.returncode:
            sys.exit('render failed')
    finally:
        if not a.keep_clips:
            shutil.rmtree(work, ignore_errors=True)
    print(f'\nDONE {out}')


if __name__ == '__main__':
    main()
