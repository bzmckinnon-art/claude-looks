#!/usr/bin/env python3
"""
Gather clips from Pinterest ON THE SPOT for what the customer typed as the requested edit.
Nothing is stored between orders: each order gets its own fresh folder, deleted after the render.

  python3 engine/fetch_pinterest.py --request "<what the customer typed>" --dest work/<order>/<style> --count 40

PERSON or CATEGORY (whatever the customer types): selection is the Pinterest search itself. A pin does not
have to name the person; any GIF the search returns for it can be used. Every request: pins whose text has blocked words (shirtless,
lingerie, cartoon, meme, couple, kid...) are skipped, then every GIF is vetted automatically (vet()).
Searches run in parallel.  Needs: pip install gallery-dl
"""
import argparse, concurrent.futures as cf, hashlib, json, os, re, shutil, subprocess, sys, threading, time, urllib.request
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render as R
import order as O

# Search queries and the words a pin's text must contain, per request.
# names=None: a looks CATEGORY. Pin text describes the picture ("a young man smiling...") and almost never
# names the category, so selection is the Pinterest search itself + automatic vetting. A PERSON (any name the
# customer types) is handled the same way: the search results for the name, no name check on the pin text.
REQUESTS = {
    'pretty_boy': {'queries': ['pretty boy gif', 'pretty boy aesthetic gif', 'pretty boy model gif', 'pretty boy face gif'],
                   'names': None},
    'chad': {'queries': ['male model gif', 'handsome man gif', 'chad looksmax gif', 'male model face gif'],
             'names': None},
    'stacy': {'queries': ['female model gif', 'beautiful woman gif', 'model face gif', 'stacy looksmax gif'],
              'names': None},
}
# Never download a pin whose text says any of these (every request).
EXCLUDE = re.compile(r'shirtless|no shirt|topless|bikini|lingerie|underwear|swimsuit|naked|nude|\bbra\b|sexy|\bhot\b|'
                     r'kiss|couple|boyfriend|girlfriend|cartoon|anime|webtoon|manhwa|manga|comic|drawing|\bart\b|'
                     r'animation|meme|funny|gigachad|roblox|sims|game|\bkid\b|\bkids\b|child|baby|teen|'
                     r'sunglass|glasses|shades|aviators|' + O.BANNED.pattern, re.I)
ALIASES = {'pretty boy': 'pretty_boy', 'prettyboy': 'pretty_boy'}
TEXT_KEYS = ('title', 'grid_title', 'description', 'closeup_unified_description', 'closeup_description',
             'auto_alt_text', 'seo_alt_text', 'alt_text', 'seo_title', 'link')


def slug(req):
    r = req.strip().lower()
    return ALIASES.get(r, re.sub(r'[^a-z0-9]+', '_', r).strip('_'))


def spec_for(req):
    s = slug(req)
    if s in REQUESTS:
        return s, REQUESTS[s]
    # any other person or style the customer types: the Pinterest search results for it are used (like a
    # category), the pin text does not have to name it; every GIF is still vetted automatically
    qs = ['gif', 'aesthetic gif', 'edit gif', 'gifs', 'icons gif', 'face gif', 'interview gif', 'photoshoot gif']
    return s, {'queries': [f'{req} {q}' for q in qs], 'names': None}


def image_spec_for(req):
    """Photo searches for the overlay cards (user rule 2026-12-18: cards use images, not GIFs)."""
    s, sp = spec_for(req)
    base = {'pretty_boy': 'pretty boy', 'chad': 'male model', 'stacy': 'female model'}.get(s, req)
    qs = ['', ' aesthetic', ' photoshoot', ' icon', ' pfp', ' face', ' portrait', ' close up']
    return s, {'queries': [f'{base}{q}' for q in qs], 'names': sp['names']}


_ORB = None
DUP_MATCHES = 100   # photo duplicates (a re-post with a sticker, another crop or filter): ORB feature matches of the
                    # face crops; the user's test set: duplicates 239-339, different photos at most 45


def crop_sig(sq):
    global _ORB
    if _ORB is None:
        _ORB = cv2.ORB_create(500)
    g = cv2.cvtColor(cv2.resize(sq, (400, 400), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return _ORB.detectAndCompute(g, None)[1]


def same_photo(a, b):
    if a is None or b is None or len(a) < 2 or len(b) < 2:
        return False
    m = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a, b, k=2)
    return sum(1 for x in m if len(x) == 2 and x[0].distance < 0.75 * x[1].distance) >= DUP_MATCHES


IMG_SIDE = 1440   # stored photo size (longest side): cards are shown up to ~800 px wide, photos stay sharp


def vet_image(path, kept=None):
    """A photo for an overlay card. Rules (same as the GIFs, for one frame): a clear face (two detectors agree),
    one dominant person, close-up / medium close-up, no text or watermark, big enough, not a duplicate.
    On success the photo is re-saved (longest side IMG_SIDE) with its face-centred square crop in <path>.crop.json."""
    img = cv2.imread(path, cv2.IMREAD_COLOR)
    if img is None:
        return False, 'unreadable'
    h, w = img.shape[:2]
    if min(h, w) < 360:
        return False, 'too small'
    k = min(1.0, IMG_SIDE / max(h, w))
    if k < 1:
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA); h, w = img.shape[:2]
    f = yunet_face(img)
    if not f:
        return False, 'no clear face'
    cx, cy, fs = f
    hs, m = _faces(img)
    if not hs:
        return False, 'no clear face (second check)'
    allf = yunet_faces(img)
    if (len(hs) > 1 and hs[1] > 0.5 * hs[0]) or (len(allf) > 1 and allf[1][2] > 0.25 * allf[0][2]):
        return False, 'two or more people'
    if fs / min(h, w) < 0.22:
        return False, f'wide shot (face {fs / min(h, w):.2f} of frame)'
    side = int(np.clip(fs * 2.3, min(h, w) * 0.55, min(h, w))); side -= side % 2
    if side < 300:
        return False, 'face too small to be sharp'
    x = int(np.clip(cx - side / 2, 0, w - side)); y = int(np.clip(cy - side / 2 - fs * 0.10, 0, h - side))
    if not (x <= cx <= x + side and y <= cy <= y + side):
        return False, 'face not where the crop is'
    sq = img[y:y + side, x:x + side]
    if collage_seam(img):
        return False, 'collage (two pictures in one)'
    txt = burned_in_text([img])
    if txt:
        return False, f'text on the photo ("{txt[:20]}")'
    t = crop_sig(sq)
    for name, o in (kept or {}).items():
        if same_photo(o, t):
            return False, f'duplicate of {name}'
    cv2.imwrite(path, img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    with open(path + '.crop.json', 'w') as fh:
        json.dump({'side': side, 'x': x, 'y': y}, fh)
    return True, 'ok'


def pin_text(d):
    out = [d[k] for k in TEXT_KEYS if isinstance(d.get(k), str)]
    b = d.get('board')
    if isinstance(b, dict) and b.get('name'):
        out.append(str(b['name']))
    rs = d.get('rich_summary')
    if isinstance(rs, dict) and rs.get('display_name'):
        out.append(str(rs['display_name']))
    return ' | '.join(t for t in out if t)


IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp')


def search(query, scan, timeout=300, images=False):
    url = 'https://www.pinterest.com/search/pins/?q=' + query.replace(' ', '%20') + '&rs=typed'
    try:
        r = subprocess.run(['gallery-dl', '--range', f'1-{scan}', '-j', url], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return []
    try:
        data = json.loads(r.stdout or '[]')
    except json.JSONDecodeError:
        return []
    pins = []
    for e in data:
        if isinstance(e, list) and len(e) >= 3 and isinstance(e[1], str) and isinstance(e[2], dict) and \
                (e[1].lower().endswith(IMG_EXT) if images else e[1].endswith('.gif')):
            pins.append((e[1], pin_text(e[2])))
    return pins


# ------------------------------------------------------------------ automatic vetting (no human in the loop)
def _faces(img):
    k = min(1.0, R.DETECT_SIDE / max(img.shape[:2]))
    im = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
    g = cv2.equalizeHist(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
    h, w = g.shape
    f = R.DETECTORS[0].detectMultiScale(g, 1.15, 6, minSize=(max(24, int(min(w, h) * 0.08)),) * 2)
    return sorted((int(r[2]) for r in f), reverse=True), min(h, w)


# Second opinion on the face (YuNet, a small neural face detector, models/yunet_n_640_640.onnx from
# github.com/ShiqiYu/libfacedetection.train). The Haar detector can mistake a body part for a face; YuNet does not.
# A GIF passes only if YuNet sees the real face inside the square the renderer will crop.
_YUNET = None


def yunet_faces(img):
    """-> [(cx, cy, size)] of every face, biggest first."""
    yunet_face(img)
    h, w = img.shape[:2]
    k = 640 / max(h, w)
    pad = np.zeros((640, 640, 3), np.uint8)
    r = cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    pad[:r.shape[0], :r.shape[1]] = r
    _, fc = _YUNET.detect(pad)
    out = [((b[0] + b[2] / 2) / k, (b[1] + b[3] / 2) / k, max(b[2], b[3]) / k) for b in (fc if fc is not None else [])]
    return sorted(out, key=lambda v: -v[2])


def collage_seam(img):
    """True when the photo has a straight edge running right across it (two pictures side by side / stacked)."""
    h, w = img.shape[:2]
    g = cv2.cvtColor(cv2.resize(img, (256, max(2, int(256 * h / w)))), cv2.COLOR_BGR2GRAY).astype(np.int16)
    for a in (g, g.T):
        n = a.shape[1]
        d = np.abs(np.diff(a, axis=1))[:, int(n * 0.1):int(n * 0.9)]
        if (d > 20).mean(axis=0).max() > 0.75:
            return True
    return False


def yunet_face(img):
    """-> (cx, cy, size) of the biggest face, or None."""
    global _YUNET
    if _YUNET is None:
        _YUNET = cv2.FaceDetectorYN.create(os.path.join(R.ROOT, 'models', 'yunet_n_640_640.onnx'), '', (640, 640), 0.6, 0.3, 20)
    h, w = img.shape[:2]
    k = 640 / max(h, w)
    pad = np.zeros((640, 640, 3), np.uint8)
    r = cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    pad[:r.shape[0], :r.shape[1]] = r
    _, fc = _YUNET.detect(pad)
    if fc is None or not len(fc):
        return None
    b = max(fc, key=lambda x: x[2] * x[3])
    return ((b[0] + b[2] / 2) / k, (b[1] + b[3] / 2) / k, max(b[2], b[3]) / k)


def thumbs(path, frames=None):
    if frames is None:
        frames, _ = R.read_all(path)
    if not frames:
        return None
    return np.stack([cv2.resize(cv2.cvtColor(frames[int(len(frames) * q)], cv2.COLOR_BGR2GRAY), (24, 24),
                                interpolation=cv2.INTER_AREA).astype(np.float32) for q in (0.2, 0.5, 0.8)])


_OCR = None
MAX_GIF = 15 << 20   # bytes


def burned_in_text(frames):
    """Readable text / watermark / caption in the GIF (checked on 3 frames). -> the text found, or ''."""
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        n = int(os.environ.get('OCR_THREADS', 1))   # see cv2.setNumThreads in render.py
        _OCR = RapidOCR(intra_op_num_threads=n, inter_op_num_threads=n)
    for q in (0.2, 0.5, 0.8):
        f = frames[min(len(frames) - 1, int(len(frames) * q))]
        k = 640 / max(f.shape[:2])
        if k < 1:
            f = cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        res, _ = _OCR(f, use_cls=False)
        for box, txt, score in res or []:
            if float(score) >= 0.7 and len(re.sub(r'[^A-Za-z0-9]', '', txt)) >= 3:
                return txt
    return ''


def vet(path, kept=None):
    """-> (ok, reason). Rules: moves (not a still), not choppy, clear face in most of the GIF, one dominant
    person, close-up / medium close-up (not a wide shot), a usable window without internal cuts,
    not a re-upload of a clip already kept for this order (kept: name -> thumbs)."""
    c = R.Clip(path, min_seen=0.6)
    if not c.ok:
        return False, c.why
    seen = sum(1 for v in c.hits.values() if v) / len(c.hits)
    if seen < 0.6:
        return False, f'face visible in only {seen:.0%} of the GIF'
    win = c.window(max(3, int(c.fps * 0.5)))
    if win is None:
        return False, 'no clean 0.5 s window (internal cuts everywhere)'
    frames, _ = R.read_all(path)   # (decoded once here for the remaining checks and the thumbnails)
    side, x0, y0 = win[1]
    found = [v for v in (yunet_face(frames[i]) for i in np.linspace(0, len(frames) - 1, 8).astype(int)) if v]
    if len(found) < 4:
        return False, 'no clear face (second check)'
    if sum(1 for v in found if x0 <= v[0] <= x0 + side and y0 <= v[1] <= y0 + side) < 0.75 * len(found):
        return False, 'face not where the crop is (body shot)'
    idx = np.linspace(0, len(frames) - 1, min(16, len(frames))).astype(int)
    sizes, multi = [], 0
    for i in idx:
        fs, m = _faces(frames[i])
        if fs:
            sizes.append(fs[0] / m)
            if len(fs) > 1 and fs[1] > 0.5 * fs[0]:
                multi += 1
    if sizes and np.median(sizes) < 0.25:
        return False, f'wide shot (face {np.median(sizes):.2f} of frame)'
    if multi / len(idx) >= 0.3:
        return False, 'two or more people in frame'
    txt = burned_in_text(frames)
    if txt:
        return False, f'text on the GIF ("{txt[:20]}")'
    t = thumbs(path, frames)
    for name, o in (kept or {}).items():
        if float(np.mean(np.abs(o - t))) < 9:
            return False, f'duplicate of {name}'
    return True, 'ok'


def _memory_limit():
    """Bytes this container may use (cgroup limit), else the machine's RAM."""
    for p in ('/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory/memory.limit_in_bytes'):
        try:
            v = open(p).read().strip()
            if v != 'max' and int(v) < (1 << 50):
                return int(v)
        except (OSError, ValueError):
            pass
    try:
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (ValueError, OSError):
        return 512 << 20


def vet_workers():
    """Parallel vetting processes. Each one loads its own face + text detectors (~300 MB at peak), so the count is
    set by memory as well as CPUs. VET_WORKERS overrides (the Docker image sets 1 for 512 MB servers)."""
    if os.environ.get('VET_WORKERS', '').isdigit():
        return max(1, int(os.environ['VET_WORKERS']))
    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:
        cpus = os.cpu_count() or 1
    return max(1, min(cpus, (_memory_limit() - (600 << 20)) // (350 << 20)))


def _vet_one(path):
    try:
        if path.endswith('.jpg'):
            ok, why = vet_image(path)
            th = None
            if ok:
                im, c = cv2.imread(path), json.load(open(path + '.crop.json'))
                th = crop_sig(im[c['y']:c['y'] + c['side'], c['x']:c['x'] + c['side']])
            return path, ok, why, th
        ok, why = vet(path)
        return path, ok, why, (thumbs(path) if ok else None)
    except Exception as e:  # unreadable / broken file
        return path, False, f'error {e}', None


def gather(request, dest, count=40, scan=250, minutes=4.0, log=print, images=False):
    """Search Pinterest for the request (queries in parallel), download matching GIFs (images=True: photos, for
    the overlay cards) into dest/, vet them, delete the rejects. Returns the number of usable files in dest/."""
    name, spec = image_spec_for(request) if images else spec_for(request)
    ext = '.jpg' if images else '.gif'
    pat = re.compile('|'.join(spec['names']), re.I) if spec['names'] else None
    os.makedirs(dest, exist_ok=True)
    t0 = time.time()
    pins, seen_url = [], set()
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(search, q, scan, max(30, minutes * 60), images): q for q in spec['queries']}
        for fu in cf.as_completed(futs):
            for url, text in fu.result():
                if url not in seen_url:
                    seen_url.add(url); pins.append((url, text))
    match = [(u, t) for u, t in pins if (not pat or pat.search(t)) and not EXCLUDE.search(t)]
    named_urls = set()
    # a person: pins whose text names them come first (a name search also returns other people: friends, co-stars,
    # look-alikes); unnamed pins only fill up the rest (user rule 2026-12-12: any search result may be used)
    if not pat and request.strip().lower() not in ALIASES and slug(request) not in REQUESTS:
        words = [w for w in re.split(r'\s+', request.strip().lower()) if len(w) >= 3]
        named = lambda t: any(w in t.lower() for w in words[-1:]) or all(w in t.lower() for w in words)
        named_urls.update(m[0] for m in match if named(m[1]))
        match = [m for m in match if named(m[1])] + [m for m in match if not named(m[1])]
        log(f'   {sum(1 for m in match if named(m[1]))} of them name "{request}" (used first)')
    why = f'name "{request}" in pin text, no blocked words' if pat else 'no blocked words'
    log(f'   Pinterest: {len(pins)} {"photo" if images else "GIF"} pins found, {len(match)} pass the pin-text check ({why})')

    lock = threading.Lock()
    files, hashes = [], set()
    # a second, deeper search into the same folder keeps what it already has and never re-tries a pin
    tried_path = os.path.join(dest, 'tried.txt')
    tried = set(open(tried_path).read().split()) if os.path.exists(tried_path) else set()
    have = sorted(f for f in os.listdir(dest) if f.endswith(ext))
    hashes |= {f[:-4].split('_')[-1] for f in have}
    match = [(u, t) for u, t in match if u not in tried]
    with open(tried_path, 'a') as f:
        f.write(''.join(u + '\n' for u, _ in match[:max(count * (4 if images else 2), 30)]))

    def dl(item):   # each GIF goes straight to disk, so downloads never pile up in memory
        url, text = item
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}),
                                          timeout=60).read(MAX_GIF + 1)
        except Exception:
            return
        if len(data) > MAX_GIF:   # huge GIF: too heavy to decode on a small server, plenty of others
            return
        h = hashlib.md5(data).hexdigest()
        with lock:
            if h in hashes:
                return
            hashes.add(h)
        # named pins sort first (a_), so they are vetted and used first
        path = os.path.join(dest, ('a_' if url in named_urls else 'b_') + h + ext)
        with open(path, 'wb') as f:
            f.write(data)
        with open(path + '.txt', 'w') as f:
            f.write(text)
        del data
        with lock:
            files.append(path)
    with cf.ThreadPoolExecutor(4 if vet_workers() == 1 else 8) as ex:
        # photos: most pins fail the face checks (no face, text, groups), so 4 tries per photo needed
        list(ex.map(dl, match[:max((count - len(have)) * (4 if images else 2), 30)]))
    files.sort()
    kept, rejected = {f: (_vet_one(os.path.join(dest, f))[3] if images else thumbs(os.path.join(dest, f))) for f in have}, {}
    workers = vet_workers()

    def results():
        if workers == 1:   # small server: one GIF at a time in this process (one copy of the detectors),
            for f in files:   # and stop as soon as enough are usable
                if len(kept) >= count:
                    yield f, False, 'over count', None
                else:
                    yield _vet_one(f)
        else:
            with cf.ProcessPoolExecutor(workers) as ex:
                yield from ex.map(_vet_one, files)
    for path, ok, why, th in results():
        if ok:
            dup = next((n for n, o in kept.items() if (same_photo(o, th) if images else float(np.mean(np.abs(o - th))) < 9)), None)
            if dup:
                ok, why = False, 'duplicate'
        if ok and len(kept) < count:
            kept[os.path.basename(path)] = th
        else:
            rejected[os.path.basename(path)] = why if why == 'over count' or not ok else 'over count'
            for x in (path, path + '.txt', path + '.clip.json', path + '.crop.json'):
                if os.path.exists(x):
                    os.remove(x)
    reasons = {}
    for w in rejected.values():
        w = re.sub(r'\(.*?\)|\d+%|of .*', '', w).strip()
        reasons[w] = reasons.get(w, 0) + 1
    log(f'   vetted: {len(kept)} usable, {len(rejected)} rejected '
        + ('(' + ', '.join(f'{v} {k}' for k, v in sorted(reasons.items(), key=lambda x: -x[1])) + ')' if reasons else '')
        + f'  [{time.time() - t0:.0f}s]')
    return len(kept)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--request', '--category', dest='request', required=True,
                    help='what the customer typed: any person, style or category | chad | stacy')
    ap.add_argument('--dest', required=True, help='folder for this order\'s clips')
    ap.add_argument('--count', type=int, default=40, help='usable GIFs wanted')
    ap.add_argument('--scan', type=int, default=250, help='pins scanned per query')
    ap.add_argument('--minutes', type=float, default=4, help='search time budget')
    ap.add_argument('--images', action='store_true', help='photos for the overlay cards instead of GIFs')
    a = ap.parse_args()
    if a.request.strip().lower() == 'looksism':
        raise SystemExit('looksism = pretty boy + chad + stacy together: gather each of those')
    n = gather(a.request, a.dest, a.count, a.scan, a.minutes, log=lambda m: print(m, flush=True), images=a.images)
    print(f'{n} usable {"photos" if a.images else "GIFs"} in {a.dest}')


if __name__ == '__main__':
    main()
