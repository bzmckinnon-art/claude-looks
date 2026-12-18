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


def gather(kw, count, work, minutes):
    """Pinterest GIFs for one search into work/<search>/; searches deeper once when there are too few for no repeats."""
    print(f'   "{kw}" ({count} needed):', flush=True)
    # own process: the face + text detectors it loads are freed before the render starts
    dest = os.path.join(work, slug(kw))
    # no tight cap: keep plenty of spares (at least double), a GIF can pass vetting and still be too short for its
    # shot (a whole Split bar, a close-up), and more GIFs means more choice for every shot
    want = max(count * 2, count + 8)
    run = lambda scan, mins: subprocess.run([sys.executable, '-u', os.path.join(ENGINE, 'fetch_pinterest.py'), '--request', kw,
                                             '--dest', dest, '--count', str(want), '--scan', scan, '--minutes', str(mins)])
    have = lambda: len([f for f in os.listdir(dest) if f.endswith('.gif')]) if os.path.isdir(dest) else 0
    run('150' if count <= 60 else '300', minutes)
    if have() < count:   # a different GIF for every shot (no repeats) when Pinterest has enough: search deeper once
        print(f'   {have()} usable for {count} shots, searching deeper so no clip repeats', flush=True)
        run('600', minutes * 2)
    return have()


def gather_photos(kw, count, work, minutes):
    """Pinterest photos for the overlay cards (user rule 2026-12-18: cards use images, not GIFs) into
    work/<search>__img/. -> how many usable."""
    dest = os.path.join(work, slug(kw) + '__img')
    print(f'   "{kw}" photos for {count} cards:', flush=True)
    subprocess.run([sys.executable, '-u', os.path.join(ENGINE, 'fetch_pinterest.py'), '--request', kw, '--images',
                    '--dest', dest, '--count', str(count + 4), '--scan', '150', '--minutes', str(minutes)])
    return len([f for f in os.listdir(dest) if f.endswith('.jpg')]) if os.path.isdir(dest) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--style', required=True, help='REQUESTED EDIT as the customer typed it (a person, a category or a topic)')
    ap.add_argument('--edit', default='overlay', choices=['basic', 'overlay', 'genetics', 'dissolve', 'split'],
                    help='edit style picked on the order form')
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
    ap.add_argument('--bpm', type=float, default=None, help='the song\'s tempo when known (also from notes: "116 bpm")')
    a = ap.parse_args()
    os.chdir(ROOT)

    sys.path.insert(0, ENGINE)
    import order as O
    style = re.sub(r'\s+', ' ', a.style.strip())
    q = O.check_style(style)
    q = q or O.check_banned(style, 'requested edit') or O.check_banned(a.text, 'text on screen') \
        or O.check_banned(a.notes, 'notes')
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

    if notes.get('song_start') is not None or notes.get('song_end') is not None:
        # the customer picked a part of the song ("start the song from 13 seconds ... end it at 25 seconds"): the edit
        # is made on that part only (its length; the usual 2 s fade-out at its end)
        try:
            dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', a.song],
                                       capture_output=True, text=True).stdout.strip())
        except ValueError:
            print('QUESTION: I couldn’t read that song file. Can you import it again as an MP3 or WAV?', flush=True)
            sys.exit(4)
        s0, s1 = notes.get('song_start') or 0.0, notes.get('song_end') or dur
        if s0 >= dur or s1 > dur + 0.5 or s1 - s0 < 3:
            print(f'QUESTION: Your song is {dur:.0f} seconds long, so I can’t use {s0:g} to {s1:g} seconds of it. '
                  f'Can you give an example for me of the part you want (at least 3 seconds long), like '
                  f'“start the song from 10 seconds and end it at 25 seconds”?', flush=True)
            sys.exit(4)
        s1 = min(s1, dur)
        cut_song = os.path.join('plans', tag + '.song.wav')
        r = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', f'{s0:.3f}', '-to', f'{s1:.3f}',
                            '-i', a.song, '-vn', '-ac', '2', '-ar', '44100', cut_song])
        if r.returncode or not os.path.exists(cut_song):
            print('QUESTION: I couldn’t read that song file. Can you import it again as an MP3 or WAV?', flush=True)
            sys.exit(4)
        a.song = cut_song
        step(f'song: {s0:g}s to {s1:g}s of the file ({s1 - s0:g}s, from notes)')

    bpm = a.bpm or notes.get('bpm')
    bpm_arg = ['--bpm', f'{bpm:g}'] if bpm else []
    categories = {'pretty boy', 'chad', 'stacy', 'looksism', 'prettyboy', 'pretty boys', 'chads', 'stacys'}
    pace = None
    if a.edit == 'overlay':
        etype = a.type or notes['type'] or inspo.get('type') or ('overlay' if style.lower() in categories else 'muse')
    else:
        # the picked style stays; "faster / slower cuts" change its pace, "no overlay cards" turns cards off
        etype = a.type or a.edit
        pace = {'rapid': 'fast', 'slow-burn': 'slow'}.get(notes['type']) or {'rapid': 'fast', 'slow-burn': 'slow'}.get(inspo.get('type'))
    # overlays: the notes win (the customer asked). An inspiration edit with no cards turns cards off;
    # otherwise the picked style decides (Overlay has cards on any song, placed on its best beats).
    overlays = notes['overlays'] or ('none' if inspo.get('overlays') == 'none' or notes['type'] == 'montage' else None)
    # Genetics is about a topic ("the genetic lottery") or a person. A topic is shown with looksism faces
    # (all categories); a person or a category with their own GIFs.
    search = style
    story_path = None
    if etype == 'genetics':
        # Genetics writes its own story for whatever the customer asked for (engine/story.py): the captions, which
        # chapter shows what, and a Pinterest search per chapter. Lines the customer typed are kept as they are.
        import story as ST
        r = subprocess.run(['node', os.path.join(ENGINE, 'plan.js'), '--audio', a.song, *bpm_arg, '--bars', '1'],
                           capture_output=True, text=True)
        bars = json.loads(r.stdout.strip().splitlines()[-1])['bars'] if r.returncode == 0 and r.stdout.strip() else 8
        story = ST.write_story(style, a.text, a.seed, bars, a.notes)
        story_path = os.path.join('plans', tag + '.story.json')
        with open(story_path, 'w') as f:
            json.dump(story, f, ensure_ascii=False, indent=1)
        step(f'story ({story["source"]}, {len(story["chapters"])} chapters for a {bars}-bar song): '
             + ' | '.join(c['line'] or '' for c in story['chapters']))
        search = ','.join(dict.fromkeys(q for c in story['chapters'] for q in (c['query'], c.get('query2')) if q))

    step(f'1/3 plan: style "{style}", edit type {etype}, '
         + (f'{seconds:g}s (from notes)' if seconds else 'whole song') + (f', text "{a.text}"' if a.text else ', no text'))
    cmd = ['node', os.path.join(ENGINE, 'plan.js'), '--audio', a.song, *bpm_arg, '--category', search, '--type', etype,
           '--seed', a.seed, '--out', plan_path, '--text-style', a.text_style]
    if a.text.strip():
        cmd += ['--text', a.text]
    if seconds:
        cmd += ['--seconds', str(seconds)]
    if notes['transition']:
        cmd += ['--transition', notes['transition']]
    if overlays and etype != 'montage':
        cmd += ['--overlays', overlays]
    if pace:
        cmd += ['--pace', pace]
    if story_path:
        cmd += ['--story', story_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        err = (r.stderr.strip().splitlines() or ['?'])[-1]
        if 'TOO_MANY_LINES' in err:
            n = err.split('TOO_MANY_LINES')[-1].strip().split()[0]
            print(f'QUESTION: Your text has more lines than this song has room for (each line needs at least one bar, '
                  f'this song fits {n}). Can you use fewer lines, or a longer song? For example 3 lines like '
                  f'“the genetic lottery”, “5/10 > 7/10 > 9/10”, “it’s over”.', flush=True)
        elif 'No valid keywords' in err:
            print('QUESTION: ' + O.check_style('') , flush=True)
        elif 'Track too short' in err or 'no beat' in err:
            print('QUESTION: I couldn’t find a beat in that song. Can you import a different song, one with a clear beat?', flush=True)
        else:
            print('QUESTION: I couldn’t read that song file. Can you import it again as an MP3 or WAV?', flush=True)
        sys.exit(4)
    print(r.stdout.strip())
    plan = json.load(open(plan_path))
    shots = plan.get('gifs_needed') or plan['clip_count']

    step(f'2/3 clips: {shots} shots, gathering Pinterest GIFs for "{style}" now')
    work = os.path.join(ROOT, 'work', tag)
    try:
        # how many GIFs each search needs: a story spreads its shots over several searches
        need = plan.get('gifs_by_keyword') if story_path else None
        need = need or {kw: shots for kw in plan['keywords']}
        # overlay cards are photos: gather them first; the GIFs are then only needed for the clips (and for any
        # card left without a photo)
        cards_by_kw = {}
        for s in plan['slots']:
            for c in s.get('cards', []):
                cards_by_kw[c['keyword']] = cards_by_kw.get(c['keyword'], 0) + 1
        for kw, nc in cards_by_kw.items():
            got = gather_photos(kw, nc, work, a.fetch_minutes)
            if kw in need:
                need[kw] = max(need[kw] - min(nc, got), 1)
        fallback = plan.get('kw_fallback') or {}
        short = {}
        for kw, cnt in need.items():
            if cnt <= 0:
                continue
            n = gather(kw, cnt, work, a.fetch_minutes)
            if n >= cnt:
                continue
            if kw in fallback and fallback[kw] not in need:
                # a story search Pinterest has too few GIFs for: its wider backup search fills the rest
                short[fallback[kw]] = short.get(fallback[kw], 0) + (cnt - n)
                continue
            if 0 < n < MIN_CLIPS:
                print(f'QUESTION: I only found {n} usable Pinterest GIFs for “{kw}”, and an edit needs at least {MIN_CLIPS}. '
                      f'Can you give an example for me of another way to search for them, like their full name?', flush=True)
                sys.exit(4)
            if n == 0:
                print(f'QUESTION: I couldn’t find usable Pinterest GIFs for “{kw}”. Can you check the spelling, '
                      f'or give an example for me of who you mean (their full name)?', flush=True)
                sys.exit(4)
        for kw, cnt in short.items():
            print(f'   backup search for the story:', flush=True)
            if gather(kw, cnt, work, a.fetch_minutes) == 0:
                print('QUESTION: I couldn’t find enough Pinterest GIFs for this story. Can you give an example for me '
                      'of who should be in it, like a person’s full name or “pretty boy”?', flush=True)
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
