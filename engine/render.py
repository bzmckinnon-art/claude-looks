#!/usr/bin/env python3
"""
Render a plan (from engine/plan.js) into a 1080x1920 TikTok video.

  python3 engine/render.py --plan plans/x.json --clips library --out out/x.mp4 [--text "..."] [--text-style normal]

Clip lookup: library/<category>/* ("pretty boy" -> library/pretty_boy/). A clip is rejected (the next one is
tried) when it is a still image, a choppy GIF, has no clear face, or every window crosses an internal cut.
Unused clips are always used first; only when a pool runs out is a clip reused, from a different
moment of the GIF and never within 6 uses of its last appearance.

Every frame is composited here and piped to ffmpeg:
  base   1:1 face crop -> 1080x1080 -> glam grade -> centred on black 1080x1920 (y=420)
  cards  ref #1 overlay: tilted face cards stacked over the base on half/quarter beats
  blur   first frame of every new clip / card is motion-blurred (whip-in), when plan.transition == 'blur'
  text   the customer's text in the chosen style (TEXT_STYLES), if any
  end    no picture fade (plan.end_fade_s is 0): only the song fades out, over audio.fade_out_s (2 s)
Each slot / card starts on exactly the frame the planner put on the beat.
"""
import argparse, json, os, re, subprocess, sys
import cv2
import numpy as np
# Hosts often show many cores but allow a fraction of one: extra threads only fight over it.
cv2.setNumThreads(int(os.environ.get('CV_THREADS', 1)))
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIDEO_EXT = ('.gif', '.mp4', '.webm', '.mov', '.m4v')
CASCADES = [cv2.data.haarcascades + n for n in
            ('haarcascade_frontalface_default.xml', 'haarcascade_frontalface_alt2.xml', 'haarcascade_profileface.xml')]
DETECTORS = [cv2.CascadeClassifier(p) for p in CASCADES]

# On-screen text styles (values measured on reference #2 at 1080 px width).
TEXT_STYLES = {
    'normal': {
        'font': os.path.join(ROOT, 'fonts', 'TikTokSans-600.ttf'),  # TikTok Sans SemiBold
        'size': 58,              # px at 1080 wide
        'tracking': -2,          # px between letters (TikTok captions are set tight)
        'stroke': 3,             # black outline, px
        'line_pitch': 70,        # baseline to baseline
        'last_baseline': 0.866,  # last line's baseline, fraction of the square's height
        'max_width': 940,        # wrap width, px
        'fill': (255, 255, 255), 'stroke_fill': (0, 0, 0),
    },
}


# ------------------------------------------------------------------ clip analysis
# Memory guard: a decoded GIF is held as raw frames, so big or long GIFs are scaled down to MAX_SIDE and cut off
# at FRAME_BUDGET bytes. Clip analysis and rendering both read through here, so they always see the same frames.
MAX_SIDE = int(os.environ.get('MAX_SIDE', 720))
FRAME_BUDGET = int(os.environ.get('FRAME_BUDGET_MB', 64)) << 20
# Encoder: 1 thread + short lookahead keep x264 near 200 MB at 1080x1920 (defaults use 440 MB).
ENC_THREADS = os.environ.get('ENC_THREADS', '1')
ENC_PRESET = os.environ.get('ENC_PRESET', 'veryfast')


def read_all(path, keep=None, crop=None):
    """-> (frames, fps). With keep (a set of frame numbers) -> ({number: frame}, fps): only those frames are held,
    optionally cropped (side, x, y), so a render never holds a whole GIF in memory."""
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 10
    if fps <= 0 or fps > 120:
        fps = 10
    frames, kept, used, i = [], {}, 0, 0
    last = max(keep) if keep else None
    while used < FRAME_BUDGET and (last is None or i <= last):
        ok, f = cap.read()
        if not ok:
            break
        k = MAX_SIDE / max(f.shape[:2])
        if k < 1:
            f = cv2.resize(f, (max(2, int(f.shape[1] * k)), max(2, int(f.shape[0] * k))), interpolation=cv2.INTER_AREA)
        used += f.nbytes   # counted the same way with or without keep, so both see the same frames
        if keep is None:
            frames.append(f)
        elif i in keep:
            if crop:
                side, x, y = crop
                f = f[y:y + side, x:x + side].copy()
            kept[i] = f
        i += 1
    cap.release()
    return (frames if keep is None else kept), fps


DETECT_SIDE = 360   # faces are found on a small copy (used faces fill >= 25% of the frame, so this is plenty)


def detect_face(img):
    k = min(1.0, DETECT_SIDE / max(img.shape[:2]))
    if k < 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    g = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    h, w = g.shape
    minsz = max(24, int(min(w, h) * 0.14))   # usable clips are close-ups (face >= 25% of the frame)
    for det in DETECTORS:
        for src, flip in ((g, False), (cv2.flip(g, 1), True)):
            faces = det.detectMultiScale(src, 1.1, 5, minSize=(minsz, minsz))
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda r: r[2] * r[3])
                if flip:
                    x = w - x - fw
                return ((x + fw / 2) / k, (y + fh / 2) / k, max(fw, fh) / k)
            if det is not DETECTORS[-1]:
                break
    return None


class Clip:
    """Analysis of one GIF: motion, internal cuts, face track. Frames are not kept."""
    FIELDS = ('ok', 'why', 'fps', 'n', 'h', 'w', 'hits', 'cut_after', 'seam_ok')

    def __init__(self, path, min_seen=None):
        """min_seen: share of sampled frames that must show a face (vetting). Sampling stops as soon as that
        can no longer be reached: the GIF is rejected either way, without the remaining detections."""
        self.path, self.ok, self.why, self.min_seen = path, False, '', min_seen
        cache = path + '.clip.json'
        try:   # analysed once while gathering; the render reuses it instead of decoding + detecting again
            d = json.load(open(cache))
            if d.get('size') == os.path.getsize(path) and d.get('max_side') == MAX_SIDE:
                for k in self.FIELDS:
                    setattr(self, k, d.get(k))
                self.hits = {int(i): (tuple(v) if v else None) for i, v in (self.hits or {}).items()}
                self.cut_after = set(self.cut_after or [])
                return
        except (OSError, ValueError, TypeError):
            pass
        self._analyse()
        try:
            d = {k: getattr(self, k, None) for k in self.FIELDS}
            d['hits'] = {str(i): (list(map(float, v)) if v else None) for i, v in (d['hits'] or {}).items()}
            d['cut_after'] = sorted(d['cut_after'] or [])
            d.update(size=os.path.getsize(path), max_side=MAX_SIDE)
            json.dump(d, open(cache, 'w'))
        except (OSError, TypeError):
            pass

    def _analyse(self):
        path = self.path
        self.hits, self.cut_after, self.seam_ok, self.h, self.w = {}, set(), False, 0, 0
        frames, fps = read_all(path)
        self.fps, self.n = fps, len(frames)
        if self.n < 3:
            self.why = 'unreadable or too few frames'; return
        small = [cv2.resize(f, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32) for f in frames]
        k = max(1, int(round(fps * 0.2)))
        motion = [float(np.mean(np.abs(small[i] - small[i + k]))) for i in range(0, self.n - k, k)]
        if not motion or float(np.median(motion)) < 1.0:
            self.why = 'still image (not a GIF/video)'; return
        step = [float(np.mean(np.abs(small[i] - small[i + 1]))) for i in range(self.n - 1)]
        base = float(np.median(step)) + 1e-3
        if fps < 8 and base > 15:
            self.why = f'choppy low-frame-rate GIF ({fps:.0f} fps)'; return
        self.cut_after = {i for i, d in enumerate(step) if d > 22 and d > 3.5 * base}
        # also a new picture inside the GIF (runway flash, scene change): same test as the QA in verify_cuts
        g = [cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA)
             .astype(np.float32).ravel() for f in frames]
        for i in range(self.n - 1):
            if g[i].std() > 3 and g[i + 1].std() > 3 and float(np.corrcoef(g[i], g[i + 1])[0, 1]) < 0.3:
                self.cut_after.add(i)
        seam = float(np.mean(np.abs(small[-1] - small[0])))
        self.seam_ok = not self.cut_after and not (seam > 22 and seam > 3.5 * base) and not (
            g[-1].std() > 3 and g[0].std() > 3 and float(np.corrcoef(g[-1], g[0])[0, 1]) < 0.3)
        self.h, self.w = frames[0].shape[:2]
        sample = sorted(set(np.linspace(0, self.n - 1, min(40, self.n)).astype(int).tolist()))
        need = int(np.ceil(self.min_seen * len(sample))) if self.min_seen else 0
        order = [i for st in range(4) for i in sample[st::4]]   # spread over the GIF first
        found = 0
        self.hits = {}
        for done, i in enumerate(order, 1):
            self.hits[i] = detect_face(frames[i])
            found += bool(self.hits[i])
            if need and found + (len(order) - done) < need:
                self.ok = False
                self.why = f'face visible in under {self.min_seen:.0%} of the GIF'; return
        self.hits = dict(sorted(self.hits.items()))
        if sum(1 for v in self.hits.values() if v) < max(1, len(sample) // 3):
            self.why = 'no clear face'; return
        self.ok = True

    def window(self, need_f, avoid=(), layout='full'):
        """Best clean window of need_f source frames -> (start_frame, crop) or None.
        avoid: start frames already used; prefer windows far from them.
        layout 'eyes' / 'mouth' / 'jaw': a tight square on that part of the face (genetics close-ups); None if the
        face is too small for a sharp close-up."""
        n, looping = self.n, need_f > self.n
        if looping:
            if not self.seam_ok:
                return None
            starts = [0]
        else:
            starts = [i for i in range(0, n - need_f + 1) if not any(i <= c < i + need_f - 1 for c in self.cut_after)]
        if not starts:
            return None

        def faces(i0):
            f = [v for j, v in self.hits.items() if v and (looping or i0 <= j < i0 + need_f)]
            return f

        def score(i0):
            f = faces(i0)
            s = sum(1 + v[2] / max(self.w, self.h) for v in f)
            if avoid:
                s *= min(1.0, min(abs(i0 - a) for a in avoid) / max(1, need_f))  # different moment of the GIF
            return (s, -i0)
        best = max(starts, key=score)
        win = faces(best)
        if not win:
            return None
        cx, cy, fs = (float(np.median([v[i] for v in win])) for i in range(3))
        m = min(self.w, self.h)
        if layout in CLOSE:
            k, dy = CLOSE[layout]
            side = int(min(m, fs * k)); side -= side % 2
            if side < 170:   # too few pixels for a sharp close-up (it is shown 1080 px wide)
                return None
            x = int(np.clip(cx - side / 2, 0, self.w - side))
            y = int(np.clip(cy + fs * dy - side / 2, 0, self.h - side))
            return best, (side, x, y)
        side = int(np.clip(fs * 2.5, m * 0.55, m)); side -= side % 2
        x = int(np.clip(cx - side / 2, 0, self.w - side))
        y = int(np.clip(cy - side / 2 - fs * 0.10, 0, self.h - side))
        return best, (side, x, y)


# close-up layouts: square side (x face size) and centre offset below the face centre (x face size)
CLOSE = {'eyes': (0.95, -0.16), 'mouth': (0.8, 0.42), 'jaw': (1.25, 0.32)}


# ------------------------------------------------------------------ casting (which clip goes where)
def slug(kw):
    return re.sub(r'[^a-z0-9]+', '_', kw.lower()).strip('_')


def pool_for(clips_dir, kw):
    d = os.path.join(clips_dir, slug(kw))
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(VIDEO_EXT))


IMG_DIR = '__img'   # <clips>/<search>__img/: photos for the overlay cards (user rule 2026-12-18: cards use images)


def photos_for(clips_dir, kw):
    d = os.path.join(clips_dir, slug(kw) + IMG_DIR)
    if not os.path.isdir(d):
        return []
    return sorted(os.path.join(d, f) for f in os.listdir(d)
                  if f.endswith('.jpg') and os.path.exists(os.path.join(d, f + '.crop.json')))


def cast(plan, clips_dir, report):
    """Assign a clip + window to every slot and card, in timeline order."""
    fps = plan['fps']
    uses = []
    slots = plan['slots']
    for si, s in enumerate(slots):
        n = s['frames']
        nxt = slots[si + 1] if si + 1 < len(slots) else None
        if nxt and nxt.get('trans') in OVERLAP_TRANS:   # this clip keeps playing under the next one's transition
            n += nxt.get('trans_frames', 0)
        u = {'kind': 'slot', 'ref': s, 'kw': s['keyword'], 'start': s['start_frame'], 'n': n, 'layout': s.get('layout', 'full')}
        if s.get('jump'):
            u['jump'] = s['jump']
        if s.get('group') is not None and not s.get('jump'):   # split style: the whole bar comes from this one GIF
            grp = [x for x in slots if x.get('group') == s['group']]
            span = grp[-1]['end_frame'] - s['start_frame'] + int(round(JUMP_S * fps)) * (len(grp) - 1)
            last_next = slots[slots.index(grp[-1]) + 1] if slots.index(grp[-1]) + 1 < len(slots) else None
            if last_next and last_next.get('trans') in OVERLAP_TRANS:
                span += last_next.get('trans_frames', 0)
            u['n_group'] = span
        uses.append(u)
        if s.get('second'):
            uses.append({'kind': 'second', 'ref': s, 'kw': s['second']['keyword'], 'start': s['start_frame'], 'n': n,
                         'layout': 'full', 'owner': u})
        for c in s['cards']:
            uses.append({'kind': 'card', 'ref': c, 'kw': c['keyword'], 'start': c['start_frame'],
                         'n': c['end_frame'] - c['start_frame'], 'layout': 'full'})
    uses.sort(key=lambda u: (u['start'], u['kind'] != 'slot', u['kind'] != 'second'))
    leader = None
    cache, bad, history = {}, set(), {}
    for k, u in enumerate(uses):
        if u['kind'] == 'slot' and u.get('jump') and leader and leader.get('group_ok'):
            # punch-in jump cut: the same GIF a little further on
            st = leader['src_start'] + int(round((u['start'] - leader['start'] + u['jump'] * JUMP_S * fps) / fps * leader['src_fps']))
            u.update(path=leader['path'], src_start=st, crop=leader['crop'], src_fps=leader['src_fps'], src_n=leader['src_n'], reuse=0,
                     same_as_leader=True)
            continue
        if u['kind'] == 'card':
            # overlay cards are photos (a fresh one for every card; the least recently used once all are used)
            ph = photos_for(clips_dir, u['kw'])
            if ph:
                fresh = [p for p in ph if p not in history]
                p = fresh[0] if fresh else min(ph, key=lambda q: history[q][-1][0])
                c = json.load(open(p + '.crop.json'))
                history.setdefault(p, []).append((k, 0))
                u.update(path=p, src_start=0, crop=(c['side'], c['x'], c['y']), src_fps=1, src_n=1, still=True,
                         reuse=len(history[p]) - 1)
                continue
            report.append(f'  card at frame {u["start"]}: no photo for "{u["kw"]}", a GIF is used')
        # a story search with too few GIFs borrows from its wider backup search (plan kw_fallback), own GIFs first
        fb = (plan.get('kw_fallback') or {}).get(u['kw'])
        pool = [p for p in pool_for(clips_dir, u['kw']) + (pool_for(clips_dir, fb) if fb else []) if p not in bad]
        if not pool:
            sys.exit(f"no usable clips for '{u['kw']}' in {os.path.join(clips_dir, slug(u['kw']))}/")
        fresh = [p for p in pool if p not in history]
        recent = {p for p, h in history.items() if k - h[-1][0] <= 6}
        # unused clips first (in library order), then the least recently used, never one used in the last 6
        order = fresh + sorted((p for p in pool if p in history and p not in recent), key=lambda p: history[p][-1][0])
        if u['kind'] == 'second':   # the other panel: never the same GIF as its partner
            order = [p for p in order if p != u['owner'].get('path')] or order
        pick = None
        tries = [u['n_group'], u['n']] if u.get('n_group') else [u['n']]
        for want in tries:
            for p in order:
                if p not in cache:
                    cache[p] = Clip(p)
                    if not cache[p].ok:
                        report.append(f'  rejected {os.path.basename(p)} ({cache[p].why})')
                        bad.add(p); continue
                c = cache[p]
                need_f = max(1, int(np.ceil(want / fps * c.fps)))
                w = c.window(need_f, [h[1] for h in history.get(p, [])], u.get('layout', 'full'))
                if w:
                    pick = (p, w); break
            if pick:
                u['group_ok'] = bool(u.get('n_group')) and want == u['n_group']
                break
        if not pick and u.get('layout') in CLOSE:   # no GIF sharp enough for a close-up: a normal face shot
            for p in order:
                c = cache.get(p)
                if c and c.ok:
                    w = c.window(max(1, int(np.ceil(u['n'] / fps * c.fps))), [h[1] for h in history.get(p, [])])
                    if w:
                        pick = (p, w); u['layout'] = 'full'; break
        if not pick:
            sys.exit(f"{u['kind']} at frame {u['start']}: no usable clip left for '{u['kw']}' "
                     f"(add GIFs to {os.path.join(clips_dir, slug(u['kw']))}/)")
        p, (st, crop) = pick
        history.setdefault(p, []).append((k, st))
        u['path'], u['src_start'], u['crop'], u['src_fps'], u['src_n'] = p, st, crop, cache[p].fps, cache[p].n
        u['reuse'] = len(history[p]) - 1
        if u['kind'] == 'slot' and not u.get('jump'):
            leader = u
    return uses


OVERLAP_TRANS = ('dissolve', 'split_v', 'split_v2', 'split_h', 'slide')   # transitions that show the previous clip too
JUMP_S = 0.15   # split style: each punch-in jump cut skips this far ahead in the GIF


# ------------------------------------------------------------------ pixels
_i = np.arange(256, dtype=np.float32) / 255.0
_LUT_CONTRAST = np.clip(((_i - 0.5) * 1.06 + 0.5) * 255, 0, 255).astype(np.uint8)
_LUT_GAMMA = np.clip((_i ** (1 / 0.98)) * 255, 0, 255).astype(np.uint8)


def grade(img):
    """glam: contrast 1.06, saturation 1.10, gamma 0.98, unsharp 0.7 (same as the v1 ffmpeg chain)."""
    x = cv2.LUT(img, _LUT_CONTRAST)
    g = cv2.cvtColor(cv2.cvtColor(x, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    x = cv2.addWeighted(x, 1.10, g, -0.10, 0)
    x = cv2.LUT(x, _LUT_GAMMA)
    return cv2.addWeighted(x, 1.7, cv2.GaussianBlur(x, (5, 5), 0), -0.7, 0)


def blend(dst, layer):
    """Alpha-blend layer=(bgr, alpha, bbox) onto dst in place, only inside the layer's bounding box."""
    b, al, (y0, y1, x0, x1) = layer
    d = dst[y0:y1, x0:x1].astype(np.float32)
    dst[y0:y1, x0:x1] = (d + (b[y0:y1, x0:x1].astype(np.float32) - d) * al[y0:y1, x0:x1]).astype(np.uint8)
    return dst


def soft(img, sigma):
    """Soft defocus (gio-style transitions: no directional streaks, no shake)."""
    return cv2.GaussianBlur(img, (0, 0), sigma) if sigma > 0 else img


def ghost_in(new, prev, k, S):
    """gio-style cut (user 2026-12-18 "stop the shake, do as the gio edit does"): on the hit frame the new clip is
    already 70% in, soft, with a ghost of the old one; next frame lightly soft; then sharp."""
    if k == 0:
        a = soft(new, S / 90)
        return a if prev is None else cv2.addWeighted(a, 0.7, soft(prev, S / 70), 0.3, 0)
    if k == 1:
        return soft(new, S / 260)
    return new


def motion_blur(img, horizontal=True, length=45):
    k = np.zeros((length, length), np.float32)
    if horizontal:
        k[length // 2, :] = 1.0
    else:
        k[:, length // 2] = 1.0
    return cv2.filter2D(img, -1, k / length)


class Source:
    """Decoded frames of one use, mapped to output frames."""
    def __init__(self, u, fps, size, do_grade):
        side, x, y = u['crop']
        # decode only the source frames this use shows (cropped), never the whole GIF
        self.n_src = u['src_n']
        if u.get('still'):   # a photo (overlay card): one frame, full resolution
            im = cv2.imread(u['path'], cv2.IMREAD_COLOR)
            self.frames = {0: im[y:y + side, x:x + side].copy()} if im is not None else {}
        else:
            need = {self._idx(u, k, fps) % self.n_src for k in range(u['n'] + 1)}
            self.frames, _ = read_all(u['path'], keep=need, crop=(side, x, y))
        if not self.frames:
            raise RuntimeError(f"could not decode {u['path']}")
        self.u, self.fps, self.size, self.do_grade = u, fps, size, do_grade
        self.crop = (side, x, y)

    @staticmethod
    def _idx(u, k, fps):
        # floor, not round: rounding can step one frame past the end of the checked window and wrap the GIF back to
        # its first frame (a jump off the beat)
        return int(np.floor(u['src_start'] + k / fps * u['src_fps'] + 1e-6))

    def get(self, k):
        i = self._idx(self.u, k, self.fps) % self.n_src
        f = self.frames.get(i)
        if f is None:   # outside the planned range (never expected): nearest kept frame
            f = self.frames[min(self.frames, key=lambda j: abs(j - i))]
        sq = cv2.resize(f, (self.size, self.size), interpolation=cv2.INTER_LANCZOS4)
        return grade(sq) if self.do_grade else sq


def card_layer(img, c, S):
    """Tilted card image -> (bgr, alpha) on an SxS canvas."""
    cw = int(S * c['scale'])
    ch = cw
    if c.get('mode') == 'eyestrip':   # a wide strip of the eyes and brows (genetics)
        h = img.shape[0]
        band = img[int(h * 0.24):int(h * 0.62)]
        ch = int(cw * band.shape[0] / band.shape[1])
        card = cv2.resize(band, (cw, ch), interpolation=cv2.INTER_AREA)
    else:
        card = cv2.resize(img, (cw, cw), interpolation=cv2.INTER_AREA)
    cx, cy = S * (0.5 + c['dx']), S * (0.45 + c['dy'])
    M = cv2.getRotationMatrix2D((cw / 2, ch / 2), c['angle'], 1.0)
    M[0, 2] += cx - cw / 2
    M[1, 2] += cy - ch / 2
    bgr = cv2.warpAffine(card, M, (S, S), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    a = cv2.warpAffine(np.full((ch, cw), 255, np.uint8), M, (S, S), flags=cv2.INTER_LINEAR)
    ys, xs = np.nonzero(a)
    bbox = (ys.min(), ys.max() + 1, xs.min(), xs.max() + 1) if len(ys) else (0, 0, 0, 0)
    return bgr, (a.astype(np.float32) / 255.0)[..., None], bbox


# genetics panels: two clips on white, one above the other: (centre x, bottom edge, width, height), fractions of S
PANELS = ((0.5, 0.475, 0.86, 0.40), (0.5, 0.94, 0.86, 0.40))


def band(img, w, h):
    """A w x h picture from a face-centred square: the full width, a band around the face."""
    S = img.shape[0]
    bh = int(S * h / w)
    y0 = int(np.clip(S * 0.47 - bh / 2, 0, S - bh))
    return cv2.resize(img[y0:y0 + bh], (w, h), interpolation=cv2.INTER_AREA)


def panels(top, bottom, S):
    out = np.full((S, S, 3), 255, np.uint8)
    for img, (cx, by, pw, ph) in zip((top, bottom), PANELS):
        w, h = int(S * pw), int(S * ph)
        x0, y0 = int(S * cx - w / 2), int(S * by - h)
        out[y0:y0 + h, x0:x0 + w] = band(img, w, h)
    return out


def zoom(img, z):
    """Centre punch-in by factor z (>= 1)."""
    if z <= 1.001:
        return img
    S = img.shape[0]
    n = int(S / z)
    o = (S - n) // 2
    return cv2.resize(img[o:o + n, o:o + n], (S, S), interpolation=cv2.INTER_LINEAR)


def slide(prev, new, e, S):
    """The new clip slides in from the right over the old one, with a slanted leading edge."""
    out = prev.copy()
    off = int(S * (1 - e))
    if off >= S:
        return out
    shifted = np.zeros_like(new)
    shifted[:, off:] = new[:, :S - off]
    slant = int(S * 0.12)
    xs = np.arange(S)[None, :]
    edge = off + (np.arange(S)[:, None] * slant // S)
    mask = (xs >= edge)[..., None]
    return np.where(mask, shifted, out)


EMOJI_FONT = '/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf'
FALLBACK_FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
_CMAPS = {}


def _cmap(path):
    if path not in _CMAPS:
        try:
            from fontTools.ttLib import TTFont
            _CMAPS[path] = set(TTFont(path, fontNumber=0).getBestCmap()) if os.path.exists(path) else set()
        except Exception:   # missing or unreadable font: its characters go to the next font in line
            _CMAPS[path] = set()
    return _CMAPS[path]


def _runs(line, main_font_path):
    """Split a line into runs: ('main'|'emoji'|'fallback', text). Joiners / variation selectors stay with emoji."""
    main, emo = _cmap(main_font_path), _cmap(EMOJI_FONT)
    runs = []
    for ch in line:
        o = ord(ch)
        if o in main and o > 0x2FF0 and o in emo:
            kind = 'emoji'
        elif o in main or ch == ' ':
            kind = 'main'
        elif o in emo or o in (0x200D, 0xFE0F) or 0x1F3FB <= o <= 0x1F3FF:
            kind = 'emoji'
        else:
            kind = 'fallback'
        if runs and (runs[-1][0] == kind or (kind == 'emoji' and o in (0x200D, 0xFE0F))):
            runs[-1][1] += ch
        else:
            runs.append([kind, ch])
    return runs


def text_layer(content, style, S, baseline=None, scale=1.0):
    """The customer's text, exactly as typed (only wrapped to fit), -> (bgr, alpha, bbox) for the SxS square.
    Letters use the style's font; emoji use Noto Color Emoji; anything else DejaVu Sans Bold (never empty boxes)."""
    st = TEXT_STYLES[style]
    k = S / 1080 * scale
    size, tr, sw, pitch, maxw = (st['size'] * k, st['tracking'] * k, max(1, round(st['stroke'] * k)),
                                 st['line_pitch'] * k, st['max_width'] * k)
    try:
        emoji_src = ImageFont.truetype(EMOJI_FONT, 109)   # bitmap font: 109 px only
    except Exception:
        emoji_src = None

    def fonts(sz):
        main = ImageFont.truetype(st['font'], int(round(sz)))
        try:
            fb = ImageFont.truetype(FALLBACK_FONT, int(round(sz)))
        except Exception:
            fb = main
        return main, fb

    def emoji_img(cluster, sz):
        im = Image.new('RGBA', (300, 160), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((10, 10), cluster, font=emoji_src, embedded_color=True)
        bb = im.getbbox()
        if not bb:
            return None
        im = im.crop(bb)
        h = int(round(sz * 0.95))
        return im.resize((max(1, int(im.width * h / im.height)), h), Image.LANCZOS)

    def layout(line, fs):
        """-> (items, width); items = (x, kind, text) with x from the line start."""
        fm, ff = fs
        x, items = 0.0, []
        for kind, txt in _runs(line, st['font']):
            if kind == 'main':
                for i, ch in enumerate(txt):
                    items.append((x + fm.getlength(txt[:i]) + i * tr, 'main', ch))
                x += fm.getlength(txt) + tr * len(txt)
            elif kind == 'emoji':
                # one image per emoji cluster (base char + joiners / modifiers)
                clusters, cur = [], ''
                for ch in txt:
                    if cur and ord(ch) not in (0x200D, 0xFE0F) and not 0x1F3FB <= ord(ch) <= 0x1F3FF and not cur.endswith('\u200d'):
                        clusters.append(cur); cur = ''
                    cur += ch
                clusters.append(cur)
                for c in clusters:
                    img = emoji_img(c, fm.size) if emoji_src else None
                    if img is None:
                        continue
                    items.append((x + 2, 'emoji', img))
                    x += img.width + 4 + tr
            else:
                items.append((x, 'fallback', txt))
                x += ff.getlength(txt) + tr
        return items, max(0.0, x - tr)

    def wrap(fs):
        lines = []
        for para in content.split('\n'):
            cur = ''
            for w in para.split():
                trial = (cur + ' ' + w).strip()
                if cur and layout(trial, fs)[1] > maxw:
                    lines.append(cur); cur = w
                else:
                    cur = trial
            lines.append(cur)
        while lines and not lines[-1]:
            lines.pop()
        while lines and not lines[0]:
            lines.pop(0)
        return lines or ['']

    fs = fonts(size)
    lines = wrap(fs)
    while (max(layout(l, fs)[1] for l in lines) > maxw or len(lines) > 6) and size > 24:  # very long words / text
        size *= 0.92; pitch *= 0.92; fs = fonts(size); lines = wrap(fs)
    fm, ff = fs
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    base = (baseline if baseline is not None else st['last_baseline']) * S - pitch * (len(lines) - 1)
    laid = []
    for li, line in enumerate(lines):
        items, w = layout(line, fs)
        laid.append((S / 2 - w / 2, base + li * pitch, items))
    for layer in ('stroke', 'fill'):
        for x0, y, items in laid:
            for x, kind, obj in items:
                if kind == 'emoji':
                    if layer == 'fill':
                        im.alpha_composite(obj, (int(round(x0 + x)), int(round(y - obj.height * 0.86))))
                    continue
                font = fm if kind == 'main' else ff
                if layer == 'stroke':
                    d.text((x0 + x, y), obj, font=font, fill=st['stroke_fill'], stroke_width=sw, stroke_fill=st['stroke_fill'], anchor='ls')
                else:
                    d.text((x0 + x, y), obj, font=font, fill=st['fill'], anchor='ls')
    arr = np.array(im)
    ys, xs = np.nonzero(arr[..., 3])
    bbox = (ys.min(), ys.max() + 1, xs.min(), xs.max() + 1) if len(ys) else (0, 1, 0, 1)
    return (cv2.cvtColor(arr[..., :3], cv2.COLOR_RGB2BGR), (arr[..., 3:].astype(np.float32) / 255.0), bbox), lines


def clean_audio(path, out):
    """A copy of the song's audio as a plain stereo WAV, for files ffmpeg cannot filter (odd channel layouts)."""
    info = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=sample_rate,channels',
                           '-of', 'csv=p=0', path], capture_output=True, text=True).stdout.strip().split(',')
    sr, ch = int(info[0]), max(1, int(info[1]))
    raw = subprocess.run(['ffmpeg', '-v', 'quiet', '-vn', '-i', path, '-f', 'f32le', '-c:a', 'pcm_f32le', '-'],
                         capture_output=True).stdout   # stops where the layout breaks; what came before is kept
    raw = raw[:len(raw) // (4 * ch) * 4 * ch]
    r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(sr), '-ac', str(ch), '-i', '-', '-ac', '2', out],
                       input=raw, capture_output=True)
    if r.returncode or not os.path.exists(out):
        sys.exit('could not read the song\'s audio')
    return out


# ------------------------------------------------------------------ QA
def verify_cuts(path, plan):
    """QA: a hard cut (a new picture: low structural correlation with the frame before) may only happen on a
    planned frame, i.e. a beat. Fast motion inside a clip keeps a high correlation and is not a cut.
    -> (number of planned cuts, list of off-beat frames that look like hard cuts)."""
    sy, S = plan['canvas']['square_y'], plan['canvas']['square']
    planned = set()
    for s in plan['slots']:
        planned.add(s['start_frame'])
        for c in s['cards']:
            planned |= {c['start_frame'], c['end_frame']}
        if s.get('intro_clear_frame') is not None:
            planned.add(s['intro_clear_frame'])
        if s.get('zoom_land_frame') is not None:
            planned.add(s['zoom_land_frame'])
    for s in plan['slots']:   # a transition's own frames are planned too (split wipes finish half a beat later)
        if s.get('trans') and s.get('trans_frames'):
            planned |= set(range(s['start_frame'], s['start_frame'] + s['trans_frames'] + 1))
    planned |= {f + 1 for f in planned}          # blurred whip-in frame -> sharp frame
    fade_from = plan['total_frames'] - int(round(plan.get('end_fade_s', 0) * plan['fps'])) - 1
    cap, prev, i, off = cv2.VideoCapture(path), None, 0, []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        g = cv2.resize(cv2.cvtColor(f[sy:sy + S], cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
        if prev is not None and i not in planned and i < fade_from and g.std() > 3 and prev.std() > 3:
            corr = float(np.corrcoef(g, prev)[0, 1])
            if corr < 0.3:
                off.append(i)
        prev, i = g, i + 1
    return len([s for s in plan['slots'][1:]]), off


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', required=True)
    ap.add_argument('--clips', default=os.path.join(ROOT, 'library'))
    ap.add_argument('--audio', help='override plan.audio.file')
    ap.add_argument('--out', default='out/edit.mp4')
    ap.add_argument('--grade', default='glam', choices=['glam', 'none'])
    ap.add_argument('--text', help='override plan.text (customer on-screen text)')
    ap.add_argument('--text-style', default=None, choices=sorted(TEXT_STYLES))
    ap.add_argument('--crf', default='16')
    a = ap.parse_args()

    plan = json.load(open(a.plan))
    fps, S = plan['fps'], plan['canvas']['square']
    W, H, sy = plan['canvas']['w'], plan['canvas']['h'], plan['canvas']['square_y']
    total = plan['total_frames']
    audio = a.audio or plan['audio']['file']
    plan.setdefault('slots', [])
    for s in plan['slots']:
        s.setdefault('cards', [])
    text = plan.get('text')
    if a.text is not None:
        text = {'content': a.text, 'style': a.text_style or 'normal', 'start_frame': 0, 'end_frame': total} if a.text.strip() else None
    elif text and a.text_style:
        text['style'] = a.text_style
    blur = plan.get('transition') == 'blur'

    report = []
    uses = cast(plan, a.clips, report)
    slot_uses = [u for u in uses if u['kind'] == 'slot']
    card_uses = [u for u in uses if u['kind'] == 'card']
    for u in uses:
        if u['kind'] == 'second':
            u['owner']['second'] = u

    tl = None
    if text:
        if text['style'] not in TEXT_STYLES:
            sys.exit(f"unknown text style '{text['style']}' (available: {', '.join(TEXT_STYLES)})")
        tlayer, tlines = text_layer(text['content'], text['style'], S)
        tl = (tlayer, text.get('start_frame', 0), text.get('end_frame', total))
    # genetics: the customer's lines as chapter captions (each shown over its own frames)
    CAP_POS = {'low': (None, 1.0), 'panel_top': (PANELS[0][1] - 0.035, 0.8), 'panel_bottom': (PANELS[1][1] - 0.035, 0.8)}
    caps = []
    for c in plan.get('captions') or []:
        if c.get('style', 'normal') not in TEXT_STYLES:
            sys.exit(f"unknown text style '{c.get('style')}'")
        bl, sc = CAP_POS.get(c.get('pos', 'low'), (None, 1.0))
        layer, lines = text_layer(c['content'], c.get('style', 'normal'), S, baseline=bl, scale=sc)
        caps.append((layer, c['start_frame'], c['end_frame'], ' / '.join(lines)))

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    dur = total / fps
    fade = max(0.08, float(plan['audio'].get('fade_out_s', 0.08)))
    # some phone / TikTok files carry a channel layout ffmpeg cannot resample (e.g. LFE+LFE2): then take the first
    # two channels as plain left / right
    # (it can switch layout part-way through): rebuild the track as a plain WAV from everything that decodes
    if subprocess.run(['ffmpeg', '-v', 'error', '-vn', '-i', audio, '-af', 'afade=t=out:st=0:d=1', '-c:a', 'aac', '-f', 'null', '-'],
                      capture_output=True).returncode:
        audio = clean_audio(audio, os.path.splitext(os.path.abspath(a.out))[0] + '.audio.wav')
    enc = subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-y', '-thread_queue_size', '2', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', str(fps), '-i', '-',
         '-ss', str(plan['audio']['start_s']), '-t', f'{dur:.4f}', '-i', audio,
         '-map', '0:v', '-map', '1:a', '-c:v', 'libx264', '-preset', ENC_PRESET, '-crf', a.crf, '-pix_fmt', 'yuv420p',
         '-threads', ENC_THREADS, '-x264-params', 'rc-lookahead=5:sync-lookahead=0', '-filter_threads', '1',
         '-g', str(fps), '-c:a', 'aac', '-b:a', '192k',
         '-af', f"afade=t=out:st={max(0, dur - fade):.3f}:d={fade:.3f}", '-t', f'{dur:.4f}', '-movflags', '+faststart', a.out],
        stdin=subprocess.PIPE)

    do_grade = a.grade == 'glam'
    end_fade_f = int(round(plan.get('end_fade_s', 0) * fps))
    canvas = np.zeros((H, W, 3), np.uint8)
    sources = {}         # id(use) -> Source, kept while its clip can still be on screen
    cur_slot = -1
    live_cards = {}      # id(card use) -> Source
    frozen = []          # (bgr, alpha, end_frame) of earlier cards still stacked underneath
    flip = 0

    def src_of(u):
        if id(u) not in sources:
            sources[id(u)] = Source(u, fps, S, do_grade)
        return sources[id(u)]

    def base(si, f):
        """The slot's own picture at output frame f: layout (full / eyes / panels) and push-in zoom."""
        u = slot_uses[si]
        r, k = u['ref'], f - u['start']
        img = src_of(u).get(k)
        if r.get('layout') == 'panels' and u.get('second'):
            img = panels(img, src_of(u['second']).get(k), S)
        z = r.get('zoom')
        if z:
            img = zoom(img, z[0] + (z[1] - z[0]) * min(1.0, k / max(1, r['frames'] - 1)))
        return img

    for f in range(total):
        si = max(i for i, u in enumerate(slot_uses) if u['start'] <= f)
        if si != cur_slot:
            cur_slot = si
            frozen, live_cards = [], {}
            flip ^= 1
            keep = {id(slot_uses[j]) for j in (si - 1, si) if j >= 0}
            keep |= {id(slot_uses[j]['second']) for j in (si - 1, si) if j >= 0 and slot_uses[j].get('second')}
            for key in [k for k in sources if k not in keep]:
                del sources[key]
        u = slot_uses[si]
        r, k = u['ref'], f - u['start']
        sq = base(si, f)
        t, tf = r.get('trans'), r.get('trans_frames', 0)
        if t is None or t == 'blur':
            if (blur or t == 'blur') and k <= 1 and si > 0:
                sq = ghost_in(sq, base(si - 1, f) if k == 0 else None, k, S)
        elif k < tf:
            p = (k + 1) / (tf + 1)                 # 0..1 through the transition
            e = 1 - (1 - p) ** 2                   # ease out
            if t in OVERLAP_TRANS and si > 0:
                prev = base(si - 1, f)
                if t == 'dissolve':                # double exposure: the new clip melts in over the old one
                    sq = cv2.addWeighted(sq, 0.45 + 0.55 * p, prev, 0.55 - 0.55 * p, 0)
                elif t in ('split_v', 'split_v2'):  # the new clip takes one half first, then the whole square
                    out = prev.copy()
                    if t == 'split_v':
                        out[:, :S // 2] = sq[:, :S // 2]
                    else:
                        out[:, S // 2:] = sq[:, S // 2:]
                    sq = out
                elif t == 'split_h':
                    out = prev.copy()
                    out[:S // 2] = sq[:S // 2]
                    sq = out
                elif t == 'slide':                 # slides in from the right with a slanted edge
                    sq = slide(prev, sq, e, S)
            elif t == 'fadein':
                sq = (sq.astype(np.float32) * p).astype(np.uint8)
            elif t == 'flash':                     # white flash that settles into the clip
                w = 0.9 * (1 - p)
                sq = cv2.addWeighted(sq, 1 - w, np.full_like(sq, 255), w, 0)
            elif t == 'dip':                       # dark dip that lifts into the clip
                sq = (sq.astype(np.float32) * (0.25 + 0.75 * e)).astype(np.uint8)
            elif t == 'zoomin':                    # grows out of black from a small box
                sc = 0.42 + 0.58 * e
                n = max(2, int(S * sc))
                small = cv2.resize(sq, (n, n), interpolation=cv2.INTER_AREA)
                out = np.zeros_like(sq)
                o0 = (S - n) // 2
                out[o0:o0 + n, o0:o0 + n] = small
                sq = out
        # cards
        active = [c for c in card_uses if c['start'] <= f < c['start'] + c['n']]
        for c in card_uses:
            if c['start'] == f:
                # the card on top so far becomes a frozen layer underneath the new one
                for key, s2 in list(live_cards.items()):
                    k2 = f - 1 - s2.u['start']
                    frozen.append((card_layer(s2.get(k2), s2.u['ref'], S), s2.u['start'] + s2.u['n']))
                    del live_cards[key]
                frozen = frozen[-3:]
                live_cards[id(c)] = Source(c, fps, int(S * c['ref']['scale']), do_grade)
        frozen = [z for z in frozen if f < z[1]]
        # every card leaves on its own end frame (pre-drop sets peel back off in reverse, the top card first)
        live_cards = {key: s2 for key, s2 in live_cards.items() if f < s2.u['start'] + s2.u['n']}
        if not active:
            live_cards = {}
        sq = np.ascontiguousarray(sq)
        for lz, _ in frozen:
            blend(sq, lz)
        for key, s2 in live_cards.items():
            k2 = f - s2.u['start']
            img = s2.get(k2)
            lay = card_layer(img, s2.u['ref'], S)
            if (blur or plan.get('transition') == 'per-slot') and k2 <= 1:
                # gio-style card entry: fades in soft and ghosted over 2 frames, then sharp (no streak, no shake)
                lay = card_layer(soft(img, img.shape[0] / (70 if k2 == 0 else 220)), s2.u['ref'], S)
                lay = (lay[0], lay[1] * (0.6 if k2 == 0 else 0.88), lay[2])
            blend(sq, lay)
        for layer, c0, c1, _ in caps:
            if c0 <= f < c1:
                blend(sq, layer)
        if tl and tl[1] <= f < tl[2]:
            blend(sq, tl[0])
        if end_fade_f and f >= total - end_fade_f:
            sq = (sq * ((total - f - 1) / end_fade_f)).astype(np.uint8)
        canvas[sy:sy + S] = sq
        enc.stdin.write(canvas.tobytes())
        if f % 60 == 0:
            print(f'  rendering {100 * f // total}%', file=sys.stderr, flush=True)
    enc.stdin.close()
    if enc.wait():
        sys.exit('ffmpeg encode failed')

    for u in uses:
        r = u['ref']
        tag = 'card' if u['kind'] == 'card' else 'panel' if u['kind'] == 'second' else f"slot {r['slot']:02d}"
        report.append(f"  {tag:7} [{r['cut_on']:8}] f{u['start']:4d} +{u['n']:3d}  {u['kw']:12} {os.path.basename(u['path'])}"
                      f" @src{u['src_start']}" + (f" (reuse {u['reuse']}, other moment)" if u['reuse'] else ''))
    print('\n'.join(report))
    distinct = len({u['path'] for u in uses if not u.get('still')})
    photos = len({u['path'] for u in uses if u.get('still')})
    print(f"clips: {len(slot_uses)} slots + {len(card_uses)} cards = {len(uses)} shots from {distinct} different GIFs"
          + (f" + {photos} different photos (cards)" if photos else ''))
    if text:
        print(f"text ({text['style']}): " + ' / '.join(tlines))
    for _, c0, c1, joined in caps:
        print(f"caption f{c0}-{c1}: {joined}")
    got = int(subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0', '-show_entries',
                              'stream=nb_read_frames', '-of', 'csv=p=0', a.out], capture_output=True, text=True).stdout.strip() or 0)
    if audio.endswith('.audio.wav'):
        os.remove(audio)
    n_cuts, off = verify_cuts(a.out, plan)
    print(f"QA beats: {plan.get('beats_hit', '?')}/{plan.get('beats_in_video', '?')} beats hit, {n_cuts} cuts, all on planned beat frames"
          + (f"; CHECK off-beat picture changes at frames {off}" if off else "; no off-beat cuts"))
    print(f"{a.out}: {got} frames (plan {total}) {'OK' if got == total else 'MISMATCH'}")


if __name__ == '__main__':
    main()
