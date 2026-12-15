#!/usr/bin/env python3
"""
Video clips for a request when Pinterest has too few valid GIFs (some people have no GIFs at all).

  python3 engine/fetch_video.py --request "<what the customer typed>" --dest work/<order>/<style> --count 40

Order of sources (the GIFs from fetch_pinterest.py always come first). Only FAN EDITS of the person are used
(they match who customers in this niche mean by the name):
  0. (off unless PIN_VIDEOS=1) Pinterest edit videos: the video pins of a "<name> edit" search.
  1. TikTok (main source): FAN EDITS of the person only (OWN_VIDEOS=1 also takes their own videos, in turns). Their account is found
     from what the customer typed:
     an @handle typed by the customer, TikTok links in Pinterest pins, TikTok handles named in YouTube video
     titles ("Alejandrozario TIK TOK COMPILATION"), and the name written without spaces. Only accounts whose handle
     contains the name are used (no face recognition: the handle text decides). Fan edits come from TikTok edit
     accounts named after the person (<name>edits ...) and TikTok links in Pinterest pins that name the person.
     Fan edits are only a source of footage: their captions / text are rejected by vetting like on any clip.
  2. YouTube: LAST resort, only when TikTok gave not one usable clip of the person (edit videos only).

Every video is downloaded at the best quality the site has, up to 4K (TikTok usually tops out at 1080p),
cut at its scene changes into short clips (1.5-4 s, re-encoded near-lossless at the source resolution), and each
clip goes through the same vetting as a GIF (fetch_pinterest.vet: clear single face, close-up, no burned-in text,
no internal cuts, no duplicates). Clips are saved as .mp4 next to the GIFs in dest/; nothing in dest/ is deleted
except this run's own rejects.  Needs: pip install yt-dlp curl_cffi  (curl_cffi lets yt-dlp read TikTok)
"""
import argparse, concurrent.futures as cf, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from collections import Counter
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render as R
import fetch_pinterest as FP

QUALITY = 'res:2160,fps,br'          # yt-dlp sort: highest resolution up to 4K (smallest side <= 2160), then fps
MAX_VIDEO_S = 240                    # longer TikToks are usually lives / rambles: skipped
YT_MAX_VIDEO_S = 1200
YT_SECTION = '*0-300'                # YouTube: only the first 5 minutes are downloaded (compilations are long)
SEG_MIN, SEG_MAX = 1.6, 4.0          # clip length, seconds
PER_VIDEO = 8                        # clips cut from one TikTok at most (more variety across videos)
# Fan edits only (the customer-facing rule): the person's own TikToks are not used as clips. OWN_VIDEOS=1 turns
# them back on (they are still looked up, so their account's links can be told apart from fan edits).
OWN_VIDEOS = os.environ.get('OWN_VIDEOS', '0') == '1'
# Pinterest edit videos (video pins of "<name> edit"): off, Pinterest is used for GIFs only. PIN_VIDEOS=1 turns it on.
PIN_VIDEOS = os.environ.get('PIN_VIDEOS', '0') == '1'
FACE_SCAN_ONLY = True                # a video with no close-up face anywhere gives no clips (saves time)
EDIT_SEG_MIN = 1.0                   # fan edits cut fast: shorter shots are still usable clips
CLIP_CRF = os.environ.get('CLIP_CRF', '14')   # near-lossless re-encode of each clip
# titles that are not the person's own face videos (music uploads, DJ mixes, gaming, reactions)
NOT_PERSON = re.compile(r'\bdj\b|remix|official (music )?video|lyric|\bprod\b|\bbeat\b|\bsong\b|\balbum\b|\bmix\b|'
                        r'\bft\.?\b|\bfeat\b|gameplay|minecraft|fortnite|\bgta\b|valorant|controller|reacts?\b|'
                        r'reaction|podcast|full live|\blive\b', re.I)


STOP = {'tik', 'tok', 'tiktok', 'tiktoks', 'compilation', 'edit', 'edits', 'looksmax', 'looksmaxxing', 'the', 'and',
        'of', 'best', 'new', 'part', 'video', 'videos', 'full', 'his', 'her'}


def norm(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


def ytdlp(*args, timeout=300):
    try:
        p = subprocess.run([sys.executable, '-m', 'yt_dlp', '--no-warnings', '--ignore-config', *args],
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 1, '', 'timeout'


# ------------------------------------------------------------------ finding the person's TikTok account
def handles_from_youtube(name, log):
    """TikTok handles named in YouTube titles about the person: words (or two joined words) that contain the
    name, in titles that mention TikTok. -> Counter(handle -> times seen)."""
    key = norm(name)
    found = Counter()
    for q in (f'{name} tiktok', f'{name} tiktok compilation', f'{name} looksmax'):
        rc, out, _ = ytdlp('--flat-playlist', '--print', '%(title)s', f'ytsearch20:{q}', timeout=120)
        for title in out.splitlines():
            if not re.search(r'tik\s*tok', title, re.I) or NOT_PERSON.search(title) or FP.EXCLUDE.search(title):
                continue
            words = [w for w in re.findall(r'@?[A-Za-z0-9._]+', title) if w.lower().lstrip('@') not in STOP]
            words = [w.lstrip('@').strip('._') for w in words]
            # one word, or the name joined to the word right before / after it ("ALEJANDRO ZARIO" -> alejandrozario)
            cands = set(words) | {a + b for a, b in zip(words, words[1:])
                                  if (norm(a + b) == key or (' ' not in name.strip() and key in (norm(a), norm(b)))) and a.isalpha() and b.isalpha()
                                  and min(len(a), len(b)) >= 3}
            for c in cands:
                h = c.lower()
                if key and key in norm(h) and re.fullmatch(r'[a-z0-9._]{2,24}', h) and 'tiktok' not in h:
                    found[h] += 1
    return found


def handles_from_pinterest(name):
    """TikTok links in the pins Pinterest returns for the name."""
    found = Counter()
    url = 'https://www.pinterest.com/search/pins/?q=' + re.sub(r'\s+', '%20', f'{name} tiktok')
    try:
        p = subprocess.run(['gallery-dl', '--range', '1-120', '-j', url], capture_output=True, text=True, timeout=120)
        for h in re.findall(r'tiktok\.com/@([A-Za-z0-9._]+)', p.stdout):
            if norm(name) in norm(h):
                found[h.strip('.').lower()] += 1
    except Exception:
        pass
    return found


def find_accounts(request, log):
    """-> TikTok handles to try, best first."""
    typed = re.findall(r'@([A-Za-z0-9._]+)', request)
    if typed:   # the customer typed the handle: use exactly that
        return typed
    name = request.strip()
    found = handles_from_youtube(name, log) + handles_from_pinterest(name)
    words = name.lower().split()
    for g in {''.join(words), '.'.join(words), '_'.join(words)}:   # the name written as a handle
        found[g] += 0.5
    key = norm(name)
    # most mentions first; on a tie the handle closest to the name
    order = sorted(found, key=lambda h: (-found[h], abs(len(norm(h)) - len(key))))
    log(f'   TikTok accounts to try: {", ".join("@" + h for h in order[:6]) or "none found"}')
    return order[:6]


def list_tiktok(handle, n=60):
    """-> [(video_id, title, duration)] newest first ([] when the account doesn't exist or has no videos)."""
    rc, out, err = ytdlp('--flat-playlist', '--playlist-end', str(n), '--print', '%(id)s\t%(duration)s\t%(title)s',
                         f'https://www.tiktok.com/@{handle}', timeout=180)
    vids = []
    for line in out.splitlines():
        p = line.split('\t', 2)
        if len(p) == 3 and p[0].isdigit():
            d = float(p[1]) if re.fullmatch(r'[\d.]+', p[1]) else 0
            vids.append((p[0], p[2], d))
    return vids


# ------------------------------------------------------------------ download + cut + vet
def download(url, folder, extra=()):
    """Best quality up to 4K. -> path or None."""
    rc, out, err = ytdlp('-f', 'bv*/b', '-S', QUALITY, '--max-filesize', '600M', '--no-playlist', *extra,
                         '-o', os.path.join(folder, '%(id)s.%(ext)s'), '--print', 'after_move:filepath', url, timeout=600)
    paths = [l for l in out.splitlines() if os.path.exists(l)]
    return (paths[-1] if paths else None), (err.strip().splitlines() or [''])[-1]


def probe(path):
    try:
        p = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                            'stream=width,height:format=duration', '-of', 'json', path], capture_output=True, text=True, timeout=60)
        d = json.loads(p.stdout)
        s = d['streams'][0]
        return float(d['format']['duration']), int(s['width']), int(s['height'])
    except Exception:
        return 0.0, 0, 0


def scene_cuts(path):
    """Times (s) where the video cuts to a new shot."""
    p = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-an', '-vf', 'scale=128:-2,scdet=threshold=12',
                        '-f', 'null', '-'], capture_output=True, text=True, timeout=600)
    return sorted(float(t) for t in re.findall(r'lavfi\.scd\.time: ([\d.]+)', p.stderr))


FACE_FPS = 4        # face scan rate (frames per second looked at)
FACE_MIN = 0.22     # face size / shorter frame side for a close-up (vet() wants >= 0.25 on its own measure)


def face_timeline(path, dur):
    """-> [t, ...] times (s) where one clear close-up face is on screen, scanned at FACE_FPS on a small copy."""
    w, h = 360, 0
    _, sw, sh = probe(path)
    if not sw:
        return []
    h = int(round(sh * w / sw / 2)) * 2
    try:
        p = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', path, '-an', '-vf',
                            f'fps={FACE_FPS},scale={w}:{h}', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'],
                           capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        return []
    n = len(p.stdout) // (w * h * 3)
    frames = np.frombuffer(p.stdout[:n * w * h * 3], np.uint8).reshape(n, h, w, 3)
    times = []
    for i in range(n):
        f = small_face(frames[i])
        if f and f[2] / min(w, h) >= FACE_MIN:
            times.append(i / FACE_FPS)
    return times


_SMALL = None


def small_face(img):
    """Fast YuNet (320 px input; close-up faces are big) -> (cx, cy, size) of the biggest face, or None."""
    global _SMALL
    if _SMALL is None:
        _SMALL = cv2.FaceDetectorYN.create(os.path.join(R.ROOT, 'models', 'yunet_n_640_640.onnx'), '', (320, 320), 0.6, 0.3, 20)
    h, w = img.shape[:2]
    k = 320 / max(h, w)
    pad = np.zeros((320, 320, 3), np.uint8)
    r = cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA)
    pad[:r.shape[0], :r.shape[1]] = r
    _, fc = _SMALL.detect(pad)
    if fc is None or not len(fc):
        return None
    b = max(fc, key=lambda x: x[2] * x[3])
    return ((b[0] + b[2] / 2) / k, (b[1] + b[3] / 2) / k, max(b[2], b[3]) / k)


def face_segments(dur, cuts, faces, limit, seg_min=SEG_MIN):
    """Like segments(), but only where the face is on screen the whole time (runs of face samples inside a shot)."""
    if not faces:
        return []
    edges = [0.0] + [c for c in cuts if 0 < c < dur] + [dur]
    gap = 1.5 / FACE_FPS
    out = []
    for a, b in zip(edges, edges[1:]):
        a, b = a + 0.2, b - 0.2
        ts = [t for t in faces if a <= t <= b]
        runs, start, prev = [], None, None
        for t in ts:
            if start is None:
                start = prev = t
            elif t - prev > gap:
                runs.append((start, prev)); start = prev = t
            else:
                prev = t
        if start is not None:
            runs.append((start, prev))
        for r0, r1 in runs:
            r1 = min(b, r1 + 1.0 / FACE_FPS)
            t = r0
            while r1 - t >= seg_min:
                n = min(SEG_MAX, r1 - t)
                out.append((t, n))
                t += n + 1.5
    if len(out) > limit:
        step = len(out) / limit
        out = [out[int(i * step)] for i in range(limit)]
    return out


def segments(dur, cuts, limit, seg_min=SEG_MIN):
    """Shots between cuts -> (start, length) pieces of SEG_MIN..SEG_MAX s, a margin away from every cut."""
    edges = [0.0] + [c for c in cuts if 0 < c < dur] + [dur]
    out = []
    for a, b in zip(edges, edges[1:]):
        a, b = a + 0.2, b - 0.2
        t = a
        while b - t >= seg_min:
            n = min(SEG_MAX, b - t)
            out.append((t, n))
            t += n + 1.5   # a gap so two clips of one shot don't look the same
    if len(out) > limit:   # spread over the whole video
        step = len(out) / limit
        out = [out[int(i * step)] for i in range(limit)]
    return out


def cut(src, start, length, dst):
    """Clip at the source's own resolution (up to 4K), near-lossless H.264, no sound."""
    _, w, h = probe(src)
    vf = ['-vf', "scale='if(gt(iw,ih),min(3840,iw),-2)':'if(gt(iw,ih),-2,min(3840,ih))':flags=lanczos"] \
        if max(w, h) > 3840 else []
    p = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', f'{start:.3f}', '-i', src,
                        '-t', f'{length:.3f}', '-an', *vf, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', CLIP_CRF,
                        '-pix_fmt', 'yuv420p', '-threads', os.environ.get('ENC_THREADS', '1'), dst],
                       capture_output=True, timeout=600)
    return p.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 1000


def usable_count(dest):
    return len([f for f in os.listdir(dest) if f.lower().endswith(R.VIDEO_EXT)]) if os.path.isdir(dest) else 0


class Harvest:
    def __init__(self, dest, count, log):
        self.dest, self.count, self.log = dest, count, log
        self.kept = {}
        for f in os.listdir(dest):
            if f.lower().endswith(R.VIDEO_EXT):
                try:
                    self.kept[f] = FP.thumbs(os.path.join(dest, f))
                except Exception:
                    pass
        self.tried_path = os.path.join(dest, 'videos_tried.txt')
        self.tried = set(open(self.tried_path).read().split()) if os.path.exists(self.tried_path) else set()
        self.reasons = Counter()
        self.added = 0

    def need(self):
        return self.count - len(self.kept)

    def mark(self, vid):
        self.tried.add(vid)
        with open(self.tried_path, 'a') as f:
            f.write(vid + '\n')

    def take(self, src, tag, source_note, limit, seg_min=SEG_MIN):
        """Cut one downloaded video into clips, vet them, keep the good ones. -> clips kept."""
        dur, w, h = probe(src)
        if dur <= 0:
            return 0
        cuts = scene_cuts(src)
        # cut only where a close-up face is on screen (far fewer rejects); the blind cut is the backup
        segs = face_segments(dur, cuts, face_timeline(src, dur), limit, seg_min) or []
        if not segs and FACE_SCAN_ONLY is False:
            segs = segments(dur, cuts, limit, seg_min)
        tmp = tempfile.mkdtemp(dir=self.dest, prefix='.cut_')
        files = []
        for i, (s, n) in enumerate(segs):
            p = os.path.join(tmp, f'{tag}_{int(s * 10):05d}.mp4')
            if cut(src, s, n, p):
                files.append((p, s, n))
        got = 0
        workers = FP.vet_workers()
        paths = [p for p, _, _ in files]
        if workers == 1:
            results = (FP._vet_one(p) for p in paths)
        else:
            ex = cf.ProcessPoolExecutor(min(workers, 4))
            results = ex.map(FP._vet_one, paths)
        meta = {p: (s, n) for p, s, n in files}
        for path, ok, why, th in results:
            if self.need() <= 0:
                break
            if ok:
                dup = next((k for k, o in self.kept.items() if o is not None and float(abs(o - th).mean()) < 9), None)
                if dup:
                    ok, why = False, 'duplicate'
            if not ok:
                self.reasons[re.sub(r'\(.*?\)|\d+%|of .*', '', why).strip()] += 1
                continue
            name = hashlib.md5(open(path, 'rb').read()).hexdigest() + '.mp4'
            final = os.path.join(self.dest, name)
            shutil.move(path, final)
            for ext in ('.clip.json',):
                if os.path.exists(path + ext):
                    shutil.move(path + ext, final + ext)
            s, n = meta[path]
            with open(final + '.txt', 'w') as f:
                f.write(f'{source_note} @ {s:.1f}s for {n:.1f}s ({w}x{h})')
            self.kept[name] = th
            got += 1
            self.added += 1
        if workers != 1:
            ex.shutdown(cancel_futures=True)
        shutil.rmtree(tmp, ignore_errors=True)
        return got


def tiktok_links_from_pinterest(request, main):
    """TikTok videos (the person's own and fan edits) linked from Pinterest pins that name the person or their
    account. -> [(handle, video_id, title)]"""
    name = re.sub(r'@', '', request).strip()
    keys = {norm(name)} | {norm(h) for h in main}
    out, seen = [], set()
    for q in (f'{name} edit', f'{name} tiktok', name):
        url = 'https://www.pinterest.com/search/pins/?q=' + re.sub(r'\s+', '%20', q)
        try:
            p = subprocess.run(['gallery-dl', '--range', '1-150', '-j', url], capture_output=True, text=True, timeout=150)
            pins = json.loads(p.stdout or '[]')
        except Exception:
            continue
        for e in pins:
            if not (isinstance(e, list) and len(e) >= 3 and isinstance(e[2], dict)):
                continue
            m = e[2]
            text = ' '.join(str(m.get(k) or '') for k in FP.TEXT_KEYS)
            link = str(m.get('link') or '')
            hit = re.search(r'tiktok\.com/@([A-Za-z0-9._]+)/video/(\d+)', link)
            if not hit or FP.EXCLUDE.search(text):
                continue
            h, vid = hit.group(1).lower(), hit.group(2)
            if vid in seen or not any(k and (k in norm(text) or k in norm(h)) for k in keys):
                continue
            seen.add(vid)
            out.append((h, vid, (m.get('title') or m.get('grid_title') or '')[:60]))
    return out


def edit_accounts(request, main):
    """TikTok edit accounts named after the person (<name>edits, <name>.edits ...)."""
    bases = {norm(re.sub(r'@', '', request))} | {norm(h) for h in main[:1]}
    out = []
    for b in bases:
        if b:
            out += [b + 'edits', b + '.edits', b + '_edits', b + 'edit', b + '.edit', b + '_edit', b + 'edts', b + 'editz',
                    'edits' + b, 'edits.' + b, b + 'fan', b + 'fanpage', b + 'clips', b + '.clips']
    return list(dict.fromkeys(out))


def from_tiktok(request, hv, deadline, log):
    """The person's own TikToks AND fan edits of them, taken in turns. -> clips added from TikTok."""
    before = hv.added
    accounts = find_accounts(request, log)
    with cf.ThreadPoolExecutor(1) as bg:   # Pinterest links are searched while the accounts are listed
        pins_f = bg.submit(tiktok_links_from_pinterest, request, accounts)
        own, own_handles = [], []
        fan_named = [h for h in accounts if re.search(r'edit|fan|clips', h)]   # found by name but an edit account
        for h in accounts:   # the person's own account(s): the ones that exist and have videos
            if h in fan_named:
                continue
            vids = list_tiktok(h)
            if vids:
                own_handles.append(h)
                own += [(h, v, t, d) for v, t, d in vids]
                log(f'   TikTok @{h}: {len(vids)} videos (own account)')
                if len(own_handles) >= 2:
                    break
        fan = []
        for h in list(dict.fromkeys(fan_named + edit_accounts(request, own_handles or accounts))):
            if time.time() > deadline:
                break
            vids = list_tiktok(h, 30)
            if vids:
                log(f'   TikTok @{h}: {len(vids)} videos (edit account)')
                fan += [(h, v, t, d) for v, t, d in vids]
        pinned = pins_f.result()
    own_ids = {v for _, v, _, _ in own}
    for h, v, t in pinned:
        if v not in own_ids:
            (own if h in own_handles else fan).append((h, v, t, 0))
    log(f'   TikTok: {len(own)} of the person\'s own videos, {len(fan)} fan edits (edit accounts + Pinterest links)')
    ok = lambda x: x[1] not in hv.tried and not FP.EXCLUDE.search(x[2]) and (x[3] == 0 or x[3] <= MAX_VIDEO_S)
    own, fan = [x + ('own',) for x in own if ok(x)], [x + ('edit',) for x in fan if ok(x)]
    if not OWN_VIDEOS:   # fan edits only
        own = []
    queue = []   # own video, fan edit, own video, fan edit ...
    for i in range(max(len(own), len(fan))):
        queue += ([own[i]] if i < len(own) else []) + ([fan[i]] if i < len(fan) else [])
    tries, got_by = Counter(), Counter()
    dead = set()   # accounts whose first 8 videos gave nothing usable (not face videos of this person)
    tmp = tempfile.mkdtemp(prefix='tt_')
    try:
        with cf.ThreadPoolExecutor(3) as ex:   # downloads run ahead while clips are cut + vetted
            futs = {}
            def submit(k):
                if k < len(queue) and k not in futs:
                    h, v = queue[k][0], queue[k][1]
                    futs[k] = ex.submit(download, f'https://www.tiktok.com/@{h}/video/{v}', tmp)
            for k in range(3):
                submit(k)
            for k, (h, vid, title, _, kind) in enumerate(queue):
                if hv.need() <= 0 or time.time() > deadline:
                    break
                for n in range(k + 1, k + 4):
                    if n < len(queue) and queue[n][0] not in dead:
                        submit(n)
                if h in dead:
                    continue
                submit(k)
                path, err = futs[k].result()
                hv.mark(vid)
                tries[h] += 1
                if path:
                    _, w, hh = probe(path)
                    got = hv.take(path, f'tt{vid}', f'TikTok @{h} video {vid} ({kind}) "{title}"',
                                  PER_VIDEO if kind == 'own' else 12, EDIT_SEG_MIN if kind == 'edit' else SEG_MIN)
                    got_by[h] += got
                    log(f'     @{h} {vid} ({kind}, {w}x{hh}): {got} clips  [{max(hv.need(), 0)} still wanted]')
                    os.remove(path)
                if tries[h] >= 8 and got_by[h] == 0:
                    dead.add(h)
                    log(f'   @{h}: no usable clips in 8 videos, skipping this account')
            for f in futs.values():
                f.cancel()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return hv.added - before


def from_pinterest_edits(request, hv, deadline, log):
    """Fan edits Pinterest has as video pins for "<name> edit" (mostly re-uploads of TikTok edits). Like the GIFs,
    the search itself selects them; vetting decides. -> clips added."""
    before = hv.added
    name = re.sub(r'@', '', request).strip()
    pins, seen = [], set()
    for q in (f'{name} edit', f'{name} edits'):
        url = 'https://www.pinterest.com/search/pins/?q=' + re.sub(r'\s+', '%20', q)
        try:
            p = subprocess.run(['gallery-dl', '--range', '1-200', '-j', url], capture_output=True, text=True, timeout=180)
            res = json.loads(p.stdout or '[]')
        except Exception:
            continue
        for e in res:
            if not (isinstance(e, list) and len(e) >= 3 and isinstance(e[2], dict)) or e[2].get('extension') != 'mp4':
                continue
            m = e[2]
            u = str(e[1]).replace('ytdl:', '', 1)
            text = ' '.join(str(m.get(k) or '') for k in FP.TEXT_KEYS)
            if FP.EXCLUDE.search(text):
                continue
            key = re.sub(r'\W', '', u.rsplit('/', 1)[-1])
            if key in seen or key in hv.tried:
                continue
            seen.add(key)
            # pins that name the person first, then the rest of the search
            pins.append((0 if norm(name) in norm(text) else 1, len(pins), u, key, (m.get('title') or '')[:50]))
    pins.sort()
    log(f'   Pinterest: {len(pins)} edit videos for "{name} edit"')
    tmp = tempfile.mkdtemp(prefix='pv_')
    try:
        with cf.ThreadPoolExecutor(4) as ex:
            futs = [ex.submit(download, u, tmp) for _, _, u, _, _ in pins[:60]]
            for (_, _, u, key, title), fu in zip(pins, futs):
                if hv.need() <= 0 or time.time() > deadline:
                    for f in futs:
                        f.cancel()
                    break
                path, err = fu.result()
                hv.mark(key)
                if not path:
                    continue
                _, w, h = probe(path)
                got = hv.take(path, f'pv{key[:12]}', f'Pinterest edit video {u} "{title}"', 12, EDIT_SEG_MIN)
                log(f'     Pinterest edit {key[:10]} ({w}x{h}): {got} clips  [{max(hv.need(), 0)} still wanted]')
                os.remove(path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return hv.added - before


def from_youtube(request, hv, deadline, log):
    """Last resort. -> clips added from YouTube."""
    before = hv.added
    name = re.sub(r'@', '', request).strip()
    key = norm(name)
    seen, vids = set(), []
    qs = (f'{name} tiktok compilation', f'{name} tiktok', f'{name} edit', f'{name}') if OWN_VIDEOS else \
        (f'{name} edit', f'{name} edits', f'{name} tiktok edit', f'{name} edit compilation')
    for q in qs:
        rc, out, _ = ytdlp('--flat-playlist', '--print', '%(id)s\t%(duration)s\t%(title)s', f'ytsearch15:{q}', timeout=120)
        for line in out.splitlines():
            p = line.split('\t', 2)
            if len(p) < 3 or p[0] in seen:
                continue
            seen.add(p[0])
            d = float(p[1]) if re.fullmatch(r'[\d.]+', p[1]) else 0
            if key in norm(p[2]) and not NOT_PERSON.search(p[2]) and (OWN_VIDEOS or re.search(r'\bedits?\b', p[2], re.I)) and not FP.EXCLUDE.search(p[2]) \
                    and 0 < d <= YT_MAX_VIDEO_S and p[0] not in hv.tried:
                vids.append((p[0], p[2], d))
    log(f'   YouTube: {len(vids)} videos with "{name}" in the title')
    tmp = tempfile.mkdtemp(prefix='yt_')
    try:
        for vid, title, d in vids[:12]:
            if hv.need() <= 0 or time.time() > deadline:
                break
            hv.mark(vid)
            path, err = download(f'https://www.youtube.com/watch?v={vid}', tmp, ('--download-sections', YT_SECTION))
            if not path:
                log(f'     YouTube {vid}: could not download ({err[:90]})')
                continue
            _, w, h = probe(path)
            got = hv.take(path, f'yt{vid}', f'YouTube {vid} "{title[:60]}"', 30)
            log(f'     YouTube {vid} ({w}x{h}): {got} clips')
            os.remove(path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return hv.added - before


def gather(request, dest, count, minutes=8.0, log=print):
    """Fill dest/ up to count usable clips: TikTok first, YouTube only if TikTok gave none. -> usable clips in dest."""
    os.makedirs(dest, exist_ok=True)
    t0 = time.time()
    deadline = t0 + minutes * 60
    hv = Harvest(dest, count, log)
    if hv.need() <= 0:
        return usable_count(dest)
    log(f'   {len(hv.kept)} usable GIFs, {hv.need()} more wanted: looking for TikTok edits')
    # (Pinterest GIFs were gathered before this.) TikTok edits, then YouTube edits only if TikTok gave not one clip
    pv = from_pinterest_edits(request, hv, deadline, log) if PIN_VIDEOS else 0   # off: Pinterest = GIFs only
    tt = from_tiktok(request, hv, deadline, log) if hv.need() > 0 and time.time() < deadline else 0
    yt = 0
    if pv + tt == 0 and hv.need() > 0:   # not one usable edit clip anywhere else: YouTube, last resort
        log('   no usable Pinterest / TikTok edit clips: trying YouTube (last resort)')
        yt = from_youtube(request, hv, deadline + 120, log)
    reasons = ', '.join(f'{v} {k}' for k, v in hv.reasons.most_common())
    log(f'   video clips: {pv} from Pinterest edits, {tt} from TikTok edits, {yt} from YouTube'
        + (f' (rejected: {reasons})' if reasons else '')
        + f'  [{time.time() - t0:.0f}s]')
    return usable_count(dest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--request', required=True, help='what the customer typed (a name or an @tiktok handle)')
    ap.add_argument('--dest', required=True)
    ap.add_argument('--count', type=int, default=40, help='usable clips wanted in dest/ (GIFs already there count)')
    ap.add_argument('--minutes', type=float, default=8)
    a = ap.parse_args()
    n = gather(a.request, a.dest, a.count, a.minutes, log=lambda m: print(m, flush=True))
    print(f'{n} usable clips in {a.dest}')


if __name__ == '__main__':
    main()
