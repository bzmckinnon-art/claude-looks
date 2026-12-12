#!/usr/bin/env python3
"""Read an inspiration edit the customer uploaded and turn it into plan settings.

    python3 engine/inspo.py some_edit.mp4        -> prints JSON

It measures three things and nothing else (it never copies the inspiration's clips or text):
  bpm            the song's tempo (the same beat engine the edits use)
  cuts_per_beat  how fast the inspiration cuts (picture changes per beat)
  cards          whether tilted photo cards show up, and where: 'none', 'intro' (first quarter only)
                 or 'throughout'
and maps them to:
  type           'rapid' (1.5x the engine's normal pace or more), 'slow-burn' (0.3x or less) or None (keep the default);
                 the normal pace is a cut a beat at >= 107 BPM, a cut a half beat below that
  overlays       'heavy' (cards throughout), 'normal' (cards in the intro) or 'none'
The customer's notes always win over what the inspiration suggests.
"""
import json, math, os, subprocess, sys, tempfile

import cv2
import numpy as np

cv2.setNumThreads(int(os.environ.get('CV_THREADS', 1)))
ENGINE = os.path.dirname(os.path.abspath(__file__))


def song_bpm(path):
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, 'p.json')
        r = subprocess.run(['node', os.path.join(ENGINE, 'plan.js'), '--audio', path, '--category', 'stacy',
                            '--type', 'overlay', '--out', out], capture_output=True, text=True)
        if r.returncode:
            return None
        return json.load(open(out)).get('bpm')


def tilted_edges(gray):
    """Long straight edges that are clearly tilted (a photo card rotated 4-40 degrees)."""
    h, w = gray.shape
    edges = cv2.Canny(gray, 60, 160)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=40, minLineLength=int(0.28 * min(h, w)), maxLineGap=4)
    n = 0
    for x1, y1, x2, y2 in (lines[:, 0] if lines is not None else []):
        a = abs(math.degrees(math.atan2(y2 - y1, x2 - x1))) % 90
        off = min(a, 90 - a)
        if 4 <= off <= 40:
            n += 1
    return n


def analyse(path):
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    prev, cuts, card_frames, n, last_cut = None, 0, [], 0, -9
    while True:
        ok, f = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        s = cv2.resize(g, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
        hs = cv2.calcHist([cv2.resize(f, (64, 64))], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
        hs = cv2.normalize(hs, hs).ravel()
        if prev is not None:
            c = np.corrcoef(prev[0], s)[0, 1] if s.std() > 1 and prev[0].std() > 1 else 1.0
            hd = cv2.compareHist(prev[1], hs, cv2.HISTCMP_BHATTACHARYYA)
            if (c < 0.6 or hd > 0.45) and n - last_cut > 2:   # a new picture (one cut, not a flicker)
                cuts += 1
                last_cut = n
        prev = (s, hs)
        if n % 3 == 0:
            small = cv2.resize(g, (360, int(360 * g.shape[0] / g.shape[1])), interpolation=cv2.INTER_AREA)
            card_frames.append((n, tilted_edges(small) >= 2))
        n += 1
    cap.release()
    if not n:
        raise SystemExit('could not read any frames from that file')
    seconds = n / fps
    bpm = song_bpm(path)
    beats = seconds * bpm / 60 if bpm else None
    cpb = round(cuts / beats, 2) if beats else None

    quarter = n / 4
    intro = [c for i, c in card_frames if i < quarter]
    body = [c for i, c in card_frames if i >= quarter]
    intro_share = sum(intro) / max(1, len(intro))
    body_share = sum(body) / max(1, len(body))
    cards = 'throughout' if body_share >= 0.15 else 'intro' if intro_share >= 0.15 else 'none'

    etype = None
    if cpb is not None:
        normal = 1.0 if bpm >= 107 else 2.0   # the engine's own pace: a cut a beat, or a cut a half beat when slow
        etype = 'rapid' if cpb >= normal * 1.5 else 'slow-burn' if cpb <= normal * 0.3 else None
    overlays = {'throughout': 'heavy', 'intro': 'normal', 'none': 'none'}[cards]
    return {'seconds': round(seconds, 2), 'bpm': bpm, 'cuts': cuts, 'cuts_per_beat': cpb,
            'cards': cards, 'card_share_intro': round(intro_share, 2), 'card_share_body': round(body_share, 2),
            'type': etype, 'overlays': overlays}


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(analyse(sys.argv[1])))
