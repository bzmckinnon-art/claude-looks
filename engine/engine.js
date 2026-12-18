/*
 * Looks Edit Engine — shared core (browser + Node).
 *   1. analyzeAudio(): mono samples -> beat grid locked to the track's transients
 *   2. buildPlan():    beat grid + edit type + keywords -> frame-exact cut list
 * No dependencies. In the browser it sets window.LooksEngine; in Node, module.exports.
 */
(function (root) {
  'use strict';

  // ---------------------------------------------------------------- constants
  // Edit categories. "looksism" = every category together.
  const KEYWORDS = ['pretty boy', 'chad', 'stacy', 'looksism'];   // categories; any other text = its own style
  const CATEGORY_POOLS = { 'pretty boy': ['pretty boy'], chad: ['chad'], stacy: ['stacy'], looksism: ['pretty boy', 'chad', 'stacy'] };
  const ALIASES = { prettyboy: 'pretty boy', 'pretty-boy': 'pretty boy', pretty_boy: 'pretty boy', prettyboys: 'pretty boy', 'pretty boys': 'pretty boy', chads: 'chad', stacys: 'stacy', stacies: 'stacy', looksmax: 'looksism' };
  // Who a category shows. Used by the alternating "versus" edit type.
  const KEYWORD_GROUP = { 'pretty boy': 'm', chad: 'm', stacy: 'f' };
  const QUERY = { 'pretty boy': 'pretty boy gif', chad: 'male model gif', stacy: 'female model gif' };

  // Shot directives rotated through the slots. Every one is a face close-up,
  // because the renderer crops 1:1 around the face anyway.
  const SHOTS = {
    hero:   'HERO: direct, intense eye contact straight into the lens, face fills the square, glamour key light',
    eyes:   'Extreme close-up: eyes and brows, slow blink or stare, sharp catchlights',
    turn:   'Head turn: face rotates from 3/4 profile into camera, ends on eye contact',
    hair:   'Hair motion: hair flip or wind through hair, face stays in frame and lit',
    jaw:    'Jawline / side profile close-up, rim or golden-hour light, fashion styling visible at collar',
    smirk:  'Subtle smirk or half smile toward camera, soft glow, shallow depth of field',
    glance: 'Glance: eyes flick to the lens on the cut, editorial or runway lighting',
  };
  const SHOT_CYCLE = ['eyes', 'turn', 'jaw', 'hair', 'smirk', 'glance'];

  /*
   * Edit types. Cut grammar (see buildPlan):
   *   unit         'auto' = 1 beat when the beat is <= 0.56 s (>= ~107 BPM), else half a beat,
   *                so a clip lasts ~0.3-0.5 s at any tempo. 'fast' = half of auto. 'slow' = 2x auto.
   *   burst        add a half-beat cut where the track has a real off-beat hit (1-beat units only)
   *   flurry       the 2 beats before every phrase downbeat (16 beats) cut twice as fast (build-up stutter)
   *   intro        ref #1 opening: a base clip with tilted face "cards" stacked on it on every
   *                half/quarter beat for ~2 s, then the base alone for the last beat, then the body
   *   midCards     one card moment around 55% of the song (cards over a full-frame clip)
   *   transition   'blur': every new clip / card comes in soft and ghosted for 1-2 frames (gio edit; no shake)
   *   alternate    alternate m/f categories per slot;  singleSubject: one person only
   */
  const EDIT_TYPES = {
    overlay: {
      label: 'Overlay (reference #1 style, default)',
      desc: 'Card-stack intro, fast beat cuts with bursts and stutters, a mid-song card moment, blur whip-ins.',
      unit: 'auto', burst: true, flurry: true, hold: true, intro: true, midCards: true, transition: 'blur',
      alternate: false, singleSubject: false,
    },
    montage: {
      label: 'Montage',
      desc: 'Same fast cut grammar as overlay, full-frame clips only (no cards).',
      unit: 'auto', burst: true, flurry: true, hold: true, intro: false, midCards: false, transition: 'blur',
      alternate: false, singleSubject: false,
    },
    rapid: {
      label: 'Rapid fire',
      desc: 'Twice as many cuts as overlay, card-stack intro. Most aggressive.',
      unit: 'fast', burst: false, flurry: true, hold: false, intro: true, midCards: false, transition: 'blur',
      alternate: false, singleSubject: false,
    },
    'slow-burn': {
      label: 'Slow burn',
      desc: 'One clip per beat (every beat still cut), hard cuts. Calmer than overlay at slow tempos.',
      unit: 'slow', burst: false, flurry: false, hold: false, intro: false, midCards: false, transition: 'none',
      alternate: false, singleSubject: false,
    },
    versus: {
      label: 'Chad vs Stacy',
      desc: 'Overlay style, alternating male and female categories every cut.',
      unit: 'auto', burst: true, flurry: true, hold: true, intro: true, midCards: true, transition: 'blur',
      alternate: true, singleSubject: false,
    },
    muse: {
      label: 'Muse (single subject)',
      desc: 'Overlay style with one person only (whoever the customer typed).',
      unit: 'auto', burst: true, flurry: true, hold: true, intro: true, midCards: true, transition: 'blur',
      alternate: false, singleSubject: true,
    },
    // ---- styles the customer picks on the order form (2026-12-14). See SYSTEM_PROMPT.md for when each fits.
    basic: {
      label: 'Basic',
      desc: 'Just clips: full-frame shots, hard cuts on every beat, no cards, no effects.',
      unit: 'auto', burst: true, flurry: true, hold: true, intro: false, midCards: false, transition: 'none',
      alternate: false, singleSubject: false, style: 'basic',
    },
    genetics: {
      label: 'Genetics',
      desc: 'Story edit about looks and genetics (inspiration edit "genetics"): chapters with the customer\'s captions, '
        + 'a rating ladder, eye close-ups, side-by-side panels, dissolves and white flashes.',
      unit: 'beat', burst: false, flurry: false, hold: false, intro: false, midCards: false, transition: 'per-slot',
      alternate: false, singleSubject: false, style: 'genetics',
    },
    dissolve: {
      label: 'Dissolve',
      desc: 'Soft edit (inspiration edit "dissolve"): every clip melts into the next (double exposure), '
        + 'dark dips on big downbeats, slow push-in on the last clip.',
      unit: 'beat', burst: true, flurry: false, hold: false, intro: false, midCards: false, transition: 'per-slot',
      alternate: false, singleSubject: false, style: 'dissolve',
    },
  };
  // Styles shown on the order form, in order. 'overlay' is the card style (overlay / muse by request).
  const STYLES = ['basic', 'overlay', 'genetics', 'dissolve'];
  // Genetics chapters ("devices"), in story order.
  const STORY = ['hook', 'ladder', 'eyes', 'cards', 'panels', 'outro'];

  // (2026-12-12 to 2026-12-15 overlay cards needed >= 115 BPM; the user removed that rule: Overlay always has cards.)

  // On-screen text styles a customer can pick. Rendering details live in engine/render.py (TEXT_STYLES).
  const TEXT_STYLES = {
    normal: { label: 'Normal', desc: 'TikTok classic caption: TikTok Sans SemiBold, white, thin black outline, centred low on the square (ref #2).' },
  };

  // ---------------------------------------------------------------- DSP helpers
  function fftMag(re, im) { // in-place radix-2, returns nothing
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
      for (let i = 0; i < n; i += len) {
        let cr = 1, ci = 0;
        for (let k = 0; k < len / 2; k++) {
          const a = i + k, b = a + len / 2;
          const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
          re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
          const ncr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = ncr;
        }
      }
    }
  }

  // Log-magnitude spectral flux onset envelope.
  function onsetEnvelope(x, sr, hop, win) {
    const frames = Math.max(1, Math.floor((x.length - win) / hop) + 1);
    const half = win / 2, env = new Float32Array(frames), rms = new Float32Array(frames);
    const hann = new Float32Array(win);
    for (let i = 0; i < win; i++) hann[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / win);
    let prev = new Float32Array(half);
    const re = new Float64Array(win), im = new Float64Array(win);
    for (let f = 0; f < frames; f++) {
      const o = f * hop; let e = 0;
      for (let i = 0; i < win; i++) { const v = x[o + i] || 0; re[i] = v * hann[i]; im[i] = 0; e += v * v; }
      fftMag(re, im);
      let flux = 0; const cur = new Float32Array(half);
      for (let k = 1; k < half; k++) {
        cur[k] = Math.log1p(100 * Math.hypot(re[k], im[k]));
        const d = cur[k] - prev[k]; if (d > 0) flux += d;
      }
      env[f] = flux; rms[f] = Math.sqrt(e / win); prev = cur;
    }
    // remove slow trend so loud passages don't dominate
    const out = new Float32Array(frames), W = 32;
    for (let f = 0; f < frames; f++) {
      let s = 0, c = 0;
      for (let j = Math.max(0, f - W); j < Math.min(frames, f + W); j++) { s += env[j]; c++; }
      out[f] = Math.max(0, env[f] - s / c);
    }
    return { env: out, rms };
  }

  /**
   * detectHits(x, sr) -> [{ t, strength }]: the song's real drum hits (kicks, 808s, snares, claps) as a person hears
   * them: loudness-weighted spectral flux below 3 kHz, peak picking against the sound around each hit. strength is
   * relative to the median hit. "Hit every beat" = every one of these gets a cut or a card, and nothing else does.
   */
  // the hit detector listens like a person does (user 2026-12-18: "you hit beats you made up in your head"): loudness
  // weighted (linear magnitude, not log, so a quiet tick is not a hit), only below 3 kHz (kicks, 808s, snares, claps:
  // hi-hat and shaker ticks are not beats), and a hit must stand well out of the sound around it. Checked against
  // where human editors cut in the user's inspo TikToks: it matches their cuts better than log flux did.
  const HIT = { maxHz: 3000, height: 0.3, prom: 2.5, delta: 0.05, gapS: 1.2, gapHeight: 0.15, gapProm: 2.0 };
  function detectHits(x, sr, opt = {}) {
    const C = { ...HIT, ...opt };
    const ds = Math.max(1, Math.floor(sr / 11025)), srd = sr / ds;
    const y = new Float32Array(Math.floor(x.length / ds));
    for (let i = 0; i < y.length; i++) { let s = 0; for (let j = 0; j < ds; j++) s += x[i * ds + j]; y[i] = s / ds; }
    const win = 512, hop = 64, half = win / 2, fr = srd / hop;   // 46 ms windows, 5.8 ms hop
    const kMax = Math.min(half - 1, Math.round(C.maxHz / srd * win));
    const frames = Math.max(1, Math.floor((y.length - win) / hop) + 1);
    const hann = new Float32Array(win);
    for (let i = 0; i < win; i++) hann[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / win);
    const re = new Float64Array(win), im = new Float64Array(win);
    let prev = null;
    const env = new Float32Array(frames);
    for (let f = 0; f < frames; f++) {
      const o = f * hop;
      for (let i = 0; i < win; i++) { re[i] = (y[o + i] || 0) * hann[i]; im[i] = 0; }
      fftMag(re, im);
      const cur = new Float32Array(kMax + 2);
      for (let k = 1; k <= kMax + 1; k++) cur[k] = Math.sqrt(re[k] * re[k] + im[k] * im[k]);
      if (prev) {
        let flux = 0;
        for (let k = 1; k <= kMax; k++) {
          const ref = Math.max(prev[k - 1], prev[k], prev[k + 1]);        // max filter across frequency (vibrato is no hit)
          const d = cur[k] - ref; if (d > 0) flux += d;
        }
        env[f] = flux;
      }
      prev = cur;
    }
    for (let f = 0; f < Math.min(frames, Math.round(0.15 * fr)); f++) env[f] = 0;   // the song starting is not a hit
    // scale by the 99th percentile, not the maximum: one huge hit must not squash the others
    const sorted = Array.from(env).sort((a, b) => a - b);
    const top = sorted[Math.floor(0.99 * (sorted.length - 1))] || 1;
    for (let f = 0; f < frames; f++) env[f] = Math.min(3, env[f] / top);
    const preMax = Math.round(0.03 * fr), avgW = Math.round(0.1 * fr), medW = Math.round(0.3 * fr), wait = Math.round(0.03 * fr);
    const localMedian = (f) => {
      const a = Array.from(env.subarray(Math.max(0, f - medW), Math.min(frames, f + medW + 1))).sort((p, q) => p - q);
      return a[Math.floor(a.length / 2)];
    };
    const pick = (height, prom, from, to) => {
      const out = []; let lastP = -Infinity;
      for (let f = Math.max(1, from); f < Math.min(frames - 1, to); f++) {
        if (env[f] < height || env[f] < env[f + 1]) continue;
        let isMax = true;
        for (let j = Math.max(0, f - preMax); j < f; j++) if (env[j] > env[f]) { isMax = false; break; }
        if (!isMax || f - lastP <= wait) continue;
        let s = 0, c = 0;
        for (let j = Math.max(0, f - avgW); j <= Math.min(frames - 1, f + avgW); j++) { s += env[j]; c++; }
        if (env[f] < s / c + C.delta || env[f] < prom * localMedian(f)) continue;
        out.push(f); lastP = f;
      }
      return out;
    };
    let peaks = pick(C.height, C.prom, 1, frames - 1);
    // quiet stretches (no hit for > gapS): the softer hits that are still clearly there count too, so a quiet part
    // is cut on its own (softer) beats, never on made-up ones
    const gapF = Math.round(C.gapS * fr), edge = Math.round(0.25 * fr), extra = [];
    const bounds = [Math.round(0.15 * fr) - edge, ...peaks, frames + edge];
    for (let i = 0; i + 1 < bounds.length; i++) {
      if (bounds[i + 1] - bounds[i] <= gapF) continue;
      extra.push(...pick(C.gapHeight, C.gapProm, bounds[i] + edge, bounds[i + 1] - edge));
    }
    peaks = [...peaks, ...extra].sort((a, b) => a - b);
    const lag = (win / 2) / srd;
    const st = peaks.map(f => env[f]).sort((a, b) => a - b), med = st.length ? st[Math.floor(st.length / 2)] : 1;
    return peaks.map(f => ({ t: +(f / fr + lag).toFixed(4), strength: +(env[f] / (med || 1)).toFixed(3) }));
  }

  /**
   * detectDrops(x, sr, hits) -> { drops: [{ t, strength, preStart, score, rise, kind:'drop' }], intro: {t,...}|null }
   * The song's big DROPS as a listener feels them: a hit where the bass (30-150 Hz) comes back hard after a stretch
   * where it was gone (an intro, a break, a build). preStart = where that bass-less stretch starts: the pre-drop window
   * [preStart, t) is where an overlay card set lives (customer 2026-12-18: "the overlay comes right before the drop,
   * it never goes on the drop"). intro = for a song with no bass drop, the first big section start 2-5 s in
   * (like the gio edit's intro: one set before it), or null. Design agent's detector (ref5/design/drops.js, SPEC section A).
   */
  const DROP = { hop: 0.02, lowHz: [30, 150], allHz: [30, 5000], preS: 0.6, postS: 0.5, rise: 15, postMin: -12, looseRise: 12, loosePost: -20, flam: 0.06, onsetStep: 15,
    absent: 15, gapTol: 0.06, nbands: 12, novW: 1.0, merge: 0.5 };
  function dropFeatures(x, sr, C) {
    const ds = Math.max(1, Math.floor(sr / 11025)), srd = sr / ds;
    const y = new Float32Array(Math.floor(x.length / ds));
    for (let i = 0; i < y.length; i++) { let s = 0; for (let j = 0; j < ds; j++) s += x[i * ds + j]; y[i] = s / ds; }
    const win = 1024, hop = Math.round(C.hop * srd), lag = win / 2 / srd;
    const n = Math.max(1, Math.floor((y.length - win) / hop) + 1);
    const hann = new Float32Array(win); for (let i = 0; i < win; i++) hann[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / win);
    const bin = (hz) => Math.max(1, Math.round(hz / srd * win));
    const edges = []; for (let k = 0; k <= C.nbands; k++) edges.push(30 * Math.pow(5000 / 30, k / C.nbands));
    const L = new Float32Array(n), A = new Float32Array(n), B = [];
    const re = new Float64Array(win), im = new Float64Array(win);
    for (let f = 0; f < n; f++) {
      for (let i = 0; i < win; i++) { re[i] = (y[f * hop + i] || 0) * hann[i]; im[i] = 0; }
      fftMag(re, im);
      const Pw = (k) => re[k] * re[k] + im[k] * im[k];
      let l = 0, a = 0;
      for (let k = bin(C.lowHz[0]); k <= bin(C.lowHz[1]); k++) l += Pw(k);
      for (let k = bin(C.allHz[0]); k <= bin(C.allHz[1]); k++) a += Pw(k);
      L[f] = 10 * Math.log10(l + 1e-10); A[f] = 10 * Math.log10(a + 1e-10);
      const bb = new Float32Array(C.nbands);
      for (let b = 0; b < C.nbands; b++) {
        let s = 0; for (let k = bin(edges[b]); k < Math.max(bin(edges[b]) + 1, bin(edges[b + 1])); k++) s += Pw(k);
        bb[b] = 10 * Math.log10(s + 1e-10);
      }
      B.push(bb);
    }
    const Lr = pctl(L, 0.95), Ar = pctl(A, 0.95);
    for (let f = 0; f < n; f++) {
      L[f] = Math.max(-60, L[f] - Lr); A[f] = Math.max(-60, A[f] - Ar);
      for (let b = 0; b < C.nbands; b++) B[f][b] = Math.max(-60, B[f][b] - Ar);
    }
    // fine bass envelope (150 Hz low-pass, 20 ms windows, 5 ms hop): WHERE in a cluster of hits the bass comes in
    const fc = 150 / srd, K = Math.tan(Math.PI * fc), q = Math.SQRT1_2, nrm = 1 / (1 + K / q + K * K);
    const b0 = K * K * nrm, b1 = 2 * b0, a1 = 2 * (K * K - 1) * nrm, a2 = (1 - K / q + K * K) * nrm;
    const lp = new Float32Array(y.length);
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    for (let i = 0; i < y.length; i++) { const v = b0 * y[i] + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2; x2 = x1; x1 = y[i]; y2 = y1; y1 = v; lp[i] = v; }
    const fh = Math.round(0.005 * srd), fw = Math.round(0.02 * srd), nf = Math.max(1, Math.floor((lp.length - fw) / fh) + 1);
    const LF = new Float32Array(nf);
    for (let f = 0; f < nf; f++) { let e = 0; for (let i = f * fh; i < f * fh + fw; i++) e += lp[i] * lp[i]; LF[f] = 10 * Math.log10(e / fw + 1e-12); }
    return { L, A, B, lag, n, LF, lfHop: fh / srd, lfLag: fw / 2 / srd };
  }
  function pctl(a, p) { const s = Array.from(a).sort((x, y) => x - y); return s.length ? s[Math.min(s.length - 1, Math.floor(p * (s.length - 1)))] : 0; }
  function detectDrops(x, sr, hits, opt = {}) {
    const C = { ...DROP, ...opt };
    const dur = x.length / sr, { L, A, B, lag, n, LF, lfHop, lfLag } = dropFeatures(x, sr, C);
    const fi = (t) => Math.max(0, Math.min(n - 1, Math.round((t - lag) / C.hop)));
    const seg = (arr, t0, t1) => { const a = []; for (let f = fi(t0); f <= fi(t1); f++) a.push(arr[f]); return a; };
    const medS = pctl(hits.map(h => h.strength), 0.5) || 1;
    const lm = new Float32Array(n);     // bass presence, 0.1 s mean
    for (let f = 0; f < n; f++) { let s = 0, c = 0; for (let j = Math.max(0, f - 2); j <= Math.min(n - 1, f + 2); j++) { s += L[j]; c++; } lm[f] = s / c; }
    // short bass step at t: mean bass just after minus just before (where the 808 / kick actually comes in)
    const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0);
    const lfi = (t) => Math.max(0, Math.min(LF.length - 1, Math.round((t - lfLag) / lfHop)));
    const lseg = (t0, t1) => { const a = []; for (let f = lfi(t0); f <= lfi(t1); f++) a.push(LF[f]); return a; };
    const step = (t) => mean(lseg(t, t + 0.06)) - mean(lseg(t - 0.07, t - 0.02));
    // candidates: every hit, plus every sharp bass onset with no detected hit on it (an 808 coming in under a quiet
    // top end): that onset is an audible hit too and is marked added
    const pts = hits.slice();
    const R5 = Math.round(0.05 / lfHop);
    const stepAt = []; for (let f = 0; f < LF.length; f++) stepAt.push(step(f * lfHop + lfLag));
    for (let f = R5; f < LF.length - R5; f++) {
      if (stepAt[f] < C.onsetStep) continue;
      let pk = true; for (let j = f - R5; j <= f + R5 && pk; j++) if (stepAt[j] > stepAt[f]) pk = false;
      const t = f * lfHop + lfLag;
      if (pk && !hits.some(h => Math.abs(h.t - t) < 0.06)) pts.push({ t: +t.toFixed(4), strength: medS, added: true });
    }
    pts.sort((a, b) => a.t - b.t);
    const cands = [];
    for (const h of pts) {
      if (h.t < 0.3 || h.t > dur - 0.4 || h.strength < 0.6 * medS) continue;
      const pre0 = Math.max(0.05, h.t - C.preS);
      const pre = pctl(seg(L, pre0, h.t - 0.06), 0.8), post = pctl(seg(L, h.t + 0.02, Math.min(dur, h.t + C.postS)), 0.5);
      const preA = pctl(seg(A, pre0, h.t - 0.06), 0.5), postA = pctl(seg(A, h.t + 0.02, Math.min(dur, h.t + C.postS)), 0.5);
      const rise = post - pre, surge = postA - preA;
      if (rise < C.looseRise || post < C.loosePost) continue;
      const strict = rise >= C.rise && post >= C.postMin;
      // the window starts where the bass went away: walk back while it is absent (short blips tolerated)
      let f = fi(h.t - 0.06), blip = 0, start = 0;
      for (; f >= 0; f--) {
        if (lm[f] < post - C.absent) blip = 0;
        else if ((blip += C.hop) > C.gapTol) { start = (f + blip / C.hop) * C.hop + lag; break; }
      }
      if (f < 0) start = 0;
      // a flam (two hits a few ms apart): the drop starts on its FIRST hit, where the bass already comes in
      const early = hits.find(g => g.t < h.t && h.t - g.t <= C.flam && g.strength >= 0.3 * medS && step(g.t) >= step(h.t) - 3);
      cands.push({ t: early ? early.t : h.t, step: step(early ? early.t : h.t), ...(h.added && !early ? { added: true } : {}), strength: h.strength, preStart: +Math.max(0, Math.min(start, h.t)).toFixed(3), rise: +rise.toFixed(1),
        surge: +surge.toFixed(1), score: +(rise + 0.5 * Math.max(0, surge) + 2 * Math.min(2, h.strength / medS)).toFixed(1), kind: strict ? 'drop' : 'loose' });
    }
    cands.sort((a, b) => (b.kind === 'drop') - (a.kind === 'drop') || b.score - a.score);
    const all = [];
    for (const c of cands) {
      if (all.some(d => Math.abs(d.t - c.t) < C.merge)) continue;
      // the drop goes on the hit of that cluster where the bass actually jumps (biggest short step), not on a hit
      // a little before it whose long windows happen to score higher
      const grp = cands.filter(o => Math.abs(o.t - c.t) < C.merge);
      const at = grp.reduce((b, o) => (o.step > b.step + 1 ? o : b), c);
      let d = { ...c, t: at.t, step: +at.step.toFixed(1) };
      if (at.added) d.added = true; else delete d.added;
      // the bass comes in BETWEEN detected hits (an 808 entry the flux detector missed): the drop goes on the bass onset
      // itself, as an added hit (it is an audible hit: the 808 / kick coming in)
      let bt = d.t, bs = d.step;
      for (let t = d.t - 0.15; t <= d.t + 0.03; t += lfHop) { const st = step(t); if (st > bs) { bs = st; bt = t; } }
      if (bs >= d.step + 6 && bs >= 8 && !hits.some(h => Math.abs(h.t - bt) < 0.04)) d = { ...d, t: +bt.toFixed(4), step: +bs.toFixed(1), added: true };
      all.push(d);
    }
    // drops = the big ones (>= 15 dB, full bass after); loose = smaller bass entries (>= 12 dB): no set of their own,
    // but they get a hard cut and no card set may run across one
    const drops = all.filter(d => d.kind === 'drop'), loose = all.filter(d => d.kind === 'loose');
    // songs with no bass drop: the CLEAR INTRO (gio edit) = the earliest big section change (band novelty, 1 s each
    // side, local max within +-0.3 s, >= max(2.5 dB, 60% of the biggest) in 2.0-5.0 s) on a strong hit (>= 0.8 x median)
    const W = Math.round(C.novW / C.hop), nov = new Float32Array(n);
    for (let i = W; i < n - W; i++) {
      let s = 0;
      for (let b = 0; b < C.nbands; b++) {
        let m0 = 0, m1 = 0; for (let j = i - W; j < i; j++) m0 += B[j][b]; for (let j = i; j < i + W; j++) m1 += B[j][b];
        const d = (m1 - m0) / W; s += d * d;
      }
      nov[i] = Math.sqrt(s / C.nbands);
    }
    const f0 = fi(2.0), f1 = fi(Math.min(5, dur - 3)), R = Math.round(0.3 / C.hop);
    let nmax = 0; for (let f = f0; f <= f1; f++) nmax = Math.max(nmax, nov[f]);
    let intro = null;
    for (let f = f0; f <= f1 && !intro; f++) {
      let pk = nov[f] >= Math.max(2.5, 0.6 * nmax);
      for (let j = Math.max(0, f - R); pk && j <= Math.min(n - 1, f + R); j++) if (nov[j] > nov[f]) pk = false;
      if (!pk) continue;
      const t = f * C.hop + lag;
      const near = hits.filter(h => Math.abs(h.t - t) <= 0.2 && h.strength >= 0.8 * medS).sort((p, q) => q.strength - p.strength)[0];
      if (near) intro = { t: near.t, strength: near.strength, preStart: 0, nov: +nov[f].toFixed(1), score: +nov[f].toFixed(1), kind: 'intro' };
    }
    return { drops, loose, intro };
  }

  /**
   * selectCuts(hits, { period, duration, forced, holds, from, to }) -> the hits that get a cut.
   * Like a skilled editor (5 reference edits, 2026-12-18: 1.2-1.7 cuts/s, shots 0.4-2 s, cuts on the song's strongest
   * hits): the strongest hits are taken first and every other hit closer than one counted beat (0.3-0.45 s) to a taken
   * one is skipped (flams, ghost notes, weak in-between hits: the "random beats"). A shot never runs longer than
   * CUT.maxShot: a longer gap gets a cut on the strongest real hit inside it. forced = times that always get a cut (the
   * drops, a card set's base); holds = [t0, t1) stretches where no cut may go (a card set's held base clip).
   * Every cut is a real detected hit, never a grid beat.
   */
  const CUT = { k: 1.0, minShot: 0.3, maxMinShot: 0.35, floor: 0.8, maxShot: 1.2 };
  function selectCuts(hits, o = {}) {
    const C = { ...CUT, ...(o.opts || {}) };
    const P = o.period || 0.5, beatLen = P > 0.6 ? P / 2 : P;
    const minShot = Math.min(C.maxMinShot, Math.max(C.minShot, C.k * beatLen));
    const from = o.from ?? 0, to = o.to ?? Infinity, holds = o.holds || [];
    const held = (t) => holds.some(([a, b]) => t > a + 1e-6 && t < b - 1e-6);
    const pool = hits.filter(h => h.t >= from && h.t < to && !held(h.t));
    const med = median(pool.map(h => h.strength)) || 1;
    const acc = [...(o.forced || [])].filter(t => t >= from && t < to);
    // the video start counts as a cut too: no tiny pickup shot before the first cut
    const free = (t) => t - (o.t0 ?? -Infinity) >= minShot - 1e-6 && acc.every(a => Math.abs(a - t) >= minShot - 1e-6);
    const out = new Set(acc);
    for (const h of pool.filter(h => h.strength >= C.floor * med).sort((a, b) => b.strength - a.strength || a.t - b.t)) {
      if (free(h.t)) { acc.push(h.t); out.add(h.t); }
    }
    // no shot longer than maxShot: a cut on the strongest hit inside a long gap (soft hits count here)
    for (let it = 0; it < 1000; it++) {
      const b = [from, ...[...acc].sort((x, y) => x - y), Math.min(to, o.duration ?? to)];
      let added = false;
      for (let i = 0; i + 1 < b.length && !added; i++) {
        if (b[i + 1] - b[i] <= C.maxShot || holds.some(([a, e]) => b[i] >= a - 1e-6 && b[i + 1] <= e + 1e-6)) continue;
        const inside = pool.filter(h => h.t > b[i] + minShot && h.t < b[i + 1] - minShot).sort((x, y) => y.strength - x.strength);
        if (inside.length) { acc.push(inside[0].t); out.add(inside[0].t); added = true; }
      }
      if (!added) break;
    }
    return { times: [...out].sort((x, y) => x - y), minShot };
  }

  /**
   * planCardSets(hits, drops, intro, { start, end, maxSets, maxCards }) -> [{ base, drop, cards:[t], ends:[t|null], kind }]
   * WHERE the overlay goes (customer, confirmed 2026-12-18): right BEFORE a big drop, never on it (SPEC A3/A4). One
   * base clip is held to the drop; cards ghost in on real hits and stack, peel back off in reverse on later hits (gio
   * edit) and whatever is left clears with the hard cut ON the drop. Biggest drops first, at most maxSets, a 2nd only if
   * it is >= 4 s away and >= half as big. A song with no drop: ONE set in its clear intro (gio), else none.
   * base === null: the set starts with the video (the pickup clip is its base).
   */
  const SETS = { tailS: 1.5, maxWin: 4.0, minCore: 0.4, minGap: 4.0, secondRel: 0.5, extend: 1.5, afterPrev: 1.0,
    usable: 0.4, lead: 0.30, cardGap: 0.15, startPad: 0.1, two: 0.9, alone: 0.2, peelLead: 0.1, peelSeen: 0.4, firstShot: 0.35 };
  function planCardSets(hits, drops, intro, o = {}) {   // o.loose = smaller bass entries
    const C = { ...SETS, ...(o.opts || {}) };
    const start = o.start || 0, end = o.end ?? Infinity, maxSets = o.maxSets ?? 2, maxCards = o.maxCards ?? 3;
    const hs = hits.slice().sort((a, b) => a.t - b.t);
    const medS = median(hs.map(h => h.strength)) || 1;
    const chosen = [];
    for (const d of (drops || []).slice().sort((a, b) => b.score - a.score)) {
      if (chosen.length >= maxSets) break;
      if (d.t > end - C.tailS || d.t <= start) continue;
      const core = Math.max(d.preStart ?? d.t, d.t - C.maxWin, start);
      if (d.t - core < C.minCore) continue;
      if (chosen.some(c => Math.abs(c.drop - d.t) < C.minGap)) continue;
      if (chosen.length && d.score < C.secondRel * chosen[0].score) continue;
      chosen.push({ kind: 'drop', drop: d.t, core, score: d.score });
    }
    const loose = (o.loose || []).filter(d => d.t > start && d.t < end);
    if (!chosen.length) {
      // no big drop: a bass entry before the intro's section start ends the intro instead (the cards never run across
      // the bass coming in); else the clear intro (gio)
      const lz = loose.filter(d => d.t - start >= 1.0 && d.t <= end - C.tailS && (!intro || d.t < intro.t)).sort((a, b) => a.t - b.t)[0];
      if (lz) chosen.push({ kind: 'intro', drop: lz.t, core: start, score: lz.score });
      else if (intro && intro.t > start && intro.t <= end - C.tailS) chosen.push({ kind: 'intro', drop: intro.t, core: start, score: intro.score });
    }
    // (a bass entry in the song's first second is the song starting, not a drop the cards must stay clear of)
    const bumps = [...(drops || []), ...loose].map(d => d.t).filter(t => t - start >= 1.0);
    chosen.sort((a, b) => a.drop - b.drop);
    const sets = [];
    for (const c of chosen) {
      const prevDrop = sets.length ? sets[sets.length - 1].drop : null;
      // never across an earlier drop or bass entry: the span starts >= afterPrev after it
      const floorT = Math.max(start, prevDrop != null ? prevDrop + C.afterPrev : start,
        ...bumps.filter(t => t < c.drop - 0.05).map(t => t + C.afterPrev));
      const usableFrom = (s0) => {
        const out = [];
        for (const h of hs) {
          if (h.strength < C.usable * medS || h.t < Math.max(s0 + C.startPad, start + C.alone) || h.t > c.drop - C.lead) continue;
          if (out.length && h.t - out[out.length - 1].t < C.cardGap) continue;
          out.push(h);
        }
        return out;
      };
      let span = Math.max(c.core, floorT);
      let use = usableFrom(span);
      if (use.length < 3) { span = Math.max(floorT, c.core - C.extend); use = usableFrom(span); }
      let n = Math.min(maxCards, use.length);
      if (n >= 2 && c.drop - use[0].t < C.two) n = Math.min(n, 2);
      if (n < 2) continue;
      // keep the strongest, always the earliest
      const rest = use.slice(1).sort((a, b) => b.strength - a.strength || a.t - b.t).slice(0, n - 1);
      const cards = [use[0], ...rest].sort((a, b) => a.t - b.t);
      // the base: one clip from the cut before the first card (>= 0.2 s alone first) to the drop; none -> video start
      const baseCands = hs.filter(h => h.t <= cards[0].t - C.alone && h.t >= Math.max(floorT, start + C.firstShot) && h.t >= span - 0.6);
      const base = baseCands.length ? baseCands[baseCands.length - 1].t : (cards[0].t - start >= C.alone && floorT <= start + 1e-6 ? null : undefined);
      // the base clip itself must not start inside the first beat after an earlier drop (that is a set AFTER a drop)
      if (base != null && bumps.some(t => t < c.drop - 0.05 && base - t < C.afterPrev && base >= t - 0.05)) continue;
      if (base === undefined) continue;
      // peel-off (gio): real hits after the last card, before the drop; the top card leaves first; leftovers clear on the drop
      const last = cards[cards.length - 1].t;
      const after = [];
      for (const h of hs) if (h.t >= last + C.cardGap && h.t <= c.drop - C.peelLead && (!after.length || h.t - after[after.length - 1].t >= C.cardGap)) after.push(h);
      // a card that peels must have been seen on its own for a moment (>= peelSeen), else it clears with the drop
      let peel = after.filter(h => h.t - last >= C.peelSeen).sort((a, b) => b.strength - a.strength).slice(0, cards.length).sort((a, b) => a.t - b.t);
      const ends = cards.map((_, i) => { const j = cards.length - 1 - i; return j < peel.length ? peel[j].t : null; });
      sets.push({ base, drop: c.drop, cards: cards.map(h => h.t), ends, kind: c.kind, score: c.score });
    }
    return sets;
  }

  const envAt = (env, t, fr) => { const i = Math.round(t * fr); return i >= 0 && i < env.length ? env[i] : 0; };

  /**
   * analyzeAudio(samples: Float32Array mono, sr: number, opts?) ->
   *   { bpm, period, beats:[{t, strength, energy, downbeat}], halfBeats:[{t,strength}], duration }
   * Beat grid = constant-tempo grid fitted to the onset envelope, then each grid line is
   * nudged to the strongest transient within ±snapMs (no drift, but lands on the actual hit).
   */
  function analyzeAudio(x, sr, opts = {}) {
    const { minBpm = 70, maxBpm = 180, preferLo = 100, preferHi = 145, snapMs = 30 } = opts;
    // work at ~11 kHz for speed
    const ds = Math.max(1, Math.floor(sr / 11025)), srd = sr / ds;
    const y = new Float32Array(Math.floor(x.length / ds));
    for (let i = 0; i < y.length; i++) { let s = 0; for (let j = 0; j < ds; j++) s += x[i * ds + j]; y[i] = s / ds; }
    const hop = 64, win = 256, fr = srd / hop;            // ~5.8 ms resolution
    const lag = (win / 2) / srd;                          // frame f is centred at f/fr + lag
    const { env, rms } = onsetEnvelope(y, srd, hop, win);
    const duration = x.length / sr;

    // grid search: tempo (0.05 bpm) x phase (1 frame)
    let best = { score: -1 };
    for (let bpm = minBpm; bpm <= maxBpm; bpm += 0.05) {
      const P = 60 / bpm, stepF = Math.max(1, Math.round(P * fr / 120));
      for (let pf = 0; pf < P * fr; pf += stepF) {
        let s = 0, n = 0;
        for (let t = pf / fr; t < duration; t += P) { s += envAt(env, t, fr); n++; }
        let score = s / n;
        if (bpm < preferLo || bpm > preferHi) score *= 0.92; // octave preference: TikTok edits live ~100-145
        if (score > best.score) best = { score, bpm, phase: pf / fr };
      }
    }
    // refine: least-squares fit of tempo + phase to the strong transients nearest each grid line
    // (the coarse search is 0.05 BPM; over 20+ s that alone can drift by a frame or more)
    for (let it = 0; it < 4; it++) {
      const P0 = 60 / best.bpm, w = Math.round(Math.min(0.06, P0 / 4) * fr), pts = [];
      for (let k = 0, t = best.phase; t < duration - 0.05; k++, t = best.phase + k * P0) {
        const c = Math.round(t * fr); let bi = c, bv = -1;
        for (let i = c - w; i <= c + w; i++) if (i >= 0 && i < env.length && env[i] > bv) { bv = env[i]; bi = i; }
        pts.push([k, bi / fr, bv]);
      }
      const med = median(pts.map(q => q[2]));
      const use = pts.filter(q => q[2] >= med);
      if (use.length < 4) break;
      const n = use.length, sx = use.reduce((a, q) => a + q[0], 0), sy = use.reduce((a, q) => a + q[1], 0);
      const sxx = use.reduce((a, q) => a + q[0] * q[0], 0), sxy = use.reduce((a, q) => a + q[0] * q[1], 0);
      const slope = (n * sxy - sx * sy) / (n * sxx - sx * sx), icpt = (sy - slope * sx) / n;
      if (!(slope > 0.2 && slope < 1.5)) break;
      best.bpm = 60 / slope; best.phase = icpt;
    }
    while (best.phase < 0) best.phase += 60 / best.bpm;
    const P = 60 / best.bpm;
    const snap = (t) => {
      const w = Math.round(snapMs / 1000 * fr), c = Math.round(t * fr);
      let bi = c, bv = -1;
      for (let i = c - w; i <= c + w; i++) if (i >= 0 && i < env.length && env[i] > bv) { bv = env[i]; bi = i; }
      return { t: bi / fr + lag, strength: bv };
    };
    const beats = [], halfBeats = [], quarterBeats = [];
    for (let t = best.phase; t < duration - 0.05; t += P) {
      // 16th-note positions (between beat and half, half and next beat), snapped to the song's transients like the
      // beats: songs put hits there too (hi-hat rolls, syncopated kicks), and every strong hit gets a cut
      for (const f of [0.25, 0.75]) {
        if (t + f * P < duration - 0.05) { const u = snap(t + f * P); quarterBeats.push({ t: +u.t.toFixed(4), strength: u.strength }); }
        else quarterBeats.push(null);
      }
      const b = snap(t);
      const i0 = Math.round(t * fr), i1 = Math.min(rms.length, Math.round((t + P) * fr));
      let e = 0; for (let i = i0; i < i1; i++) e += rms[i]; e /= Math.max(1, i1 - i0);
      beats.push({ t: +b.t.toFixed(4), grid: +t.toFixed(4), strength: b.strength, energy: e });
      if (t + P / 2 < duration - 0.05) {
        const h = snap(t + P / 2); halfBeats.push({ t: +h.t.toFixed(4), strength: h.strength });
      }
    }
    // bar phase: which beat index mod 4 carries the accents
    const acc = [0, 0, 0, 0];
    beats.forEach((b, i) => { acc[i % 4] += b.strength; });
    const bar = acc.indexOf(Math.max(...acc));
    beats.forEach((b, i) => { b.downbeat = (i % 4) === bar; });
    const med = median(beats.map(b => b.strength));
    beats.forEach(b => { b.strong = b.strength >= med; });
    const hmed = median(halfBeats.map(h => h.strength));
    halfBeats.forEach(h => { h.hit = h.strength >= 1.35 * hmed && h.strength >= 0.6 * med; });
    return { bpm: +best.bpm.toFixed(2), period: P, beats, halfBeats, quarterBeats, duration };
  }

  function median(a) { const s = [...a].sort((p, q) => p - q); return s.length ? s[Math.floor(s.length / 2)] : 0; }

  // ---------------------------------------------------------------- planner
  function validateKeywords(kws) {
    const clean = [], rejected = [];
    for (const raw of kws) {
      let k = String(raw).trim().toLowerCase().replace(/\s+/g, ' ');
      if (!k) continue;
      k = ALIASES[k] || k;
      // known categories expand to their pools ("looksism" = all three); anything else the customer types
      // (a person, a vibe) is its own style: its clips are fetched from Pinterest for that request
      const pools = CATEGORY_POOLS[k] || (/^[a-z0-9 .'&-]{2,60}$/.test(k) ? [k] : null);
      if (pools) { for (const c of pools) if (!clean.includes(c)) clean.push(c); } else rejected.push(raw);
    }
    return { clean, rejected };
  }

  function pinterestQuery(kw) { return QUERY[kw] || `${kw} gif`; }
  function pinterestUrl(kw) {
    return 'https://www.pinterest.com/search/pins/?q=' + encodeURIComponent(pinterestQuery(kw)) + '&rs=typed';
  }

  // mulberry32: deterministic shuffles from a seed
  function rng(seed) { let a = seed >>> 0; return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

  // ---------------------------------------------------------------- style helpers
  // Genetics (story) chapters over the song's bars. Each line the customer typed becomes a chapter:
  //   a line with " > " between items  -> rating ladder, one item per beat ("5/10 > 6/10 > 7/10")
  //   a line with " vs "               -> two panels side by side, one caption each ("7/10 life vs 5/10 life")
  //   first line -> hook, last line (3+ lines) -> outro, the others -> eye close-ups / cards
  // No text: the full story without captions. Never invents text.
  function storyChapters(o, beats, bodyStartQ, lastCutT, P, overlayCards) {
    const lines = o.text && String(o.text).trim() ? String(o.text).replace(/\r/g, '').split('\n').map(l => l.trim()).filter(Boolean) : [];
    const bars = [];
    beats.forEach((b, i) => { if (b.downbeat && 4 * i > bodyStartQ && b.t + P < lastCutT) bars.push(4 * i); });
    const nBars = bars.length + 1;                       // + the stretch before the first downbeat
    let specs;
    if (lines.length) {
      const mid = ['eyes', overlayCards ? 'cards' : 'eyes', 'hook'];
      let m = 0;
      specs = lines.map((line, i) => {
        if (/\s>\s/.test(line)) return { device: 'ladder', line, items: line.split(/\s>\s/).map(x => x.trim()).filter(Boolean) };
        if (/\svs\.?\s/i.test(line)) return { device: 'panels', line, pair: line.split(/\svs\.?\s/i).map(x => x.trim()) };
        if (i === 0) return { device: 'hook', line };
        if (i === lines.length - 1 && lines.length >= 3) return { device: 'outro', line };
        return { device: mid[m++ % mid.length], line };
      });
    } else if (o.story && o.story.chapters && o.story.chapters.length) {
      // the written story (engine/story.py): cards become plain chapters when the song has no overlay cards
      specs = o.story.chapters.map(c => ({ ...c, device: c.device === 'cards' && !overlayCards ? 'hook' : c.device }));
    } else {
      const want = Math.min(STORY.length, nBars);
      const prio = ['hook', 'eyes', 'panels', 'outro', 'ladder', 'cards'].filter(d => d !== 'cards' || overlayCards).slice(0, want);
      specs = STORY.filter(d => prio.includes(d)).map(device => ({ device, line: null }));
      if (!specs.length) specs = [{ device: 'hook', line: null }];
    }
    if (lines.length && o.story && o.story.chapters) {
      // the customer's lines win; the story only lends each one its searches and close-up
      const pool = o.story.chapters.slice();
      specs.forEach(sp => {
        const i = pool.findIndex(c => c.device === sp.device);
        const src = i >= 0 ? pool.splice(i, 1)[0] : o.story.chapters[0];
        sp.query = src.query; if (src.query2) sp.query2 = src.query2; if (src.focus) sp.focus = src.focus;
      });
    }
    const needOf = sp => (sp.device === 'ladder' && sp.items ? Math.max(1, Math.ceil(sp.items.length / 4)) : 1);
    if (!lines.length && o.story) {
      // a written story drops its least important chapters until it fits the song (hook and outro stay)
      while (specs.length > 1 && specs.map(needOf).reduce((a, b) => a + b, 0) > nBars) {
        let w = specs.length - 1;
        specs.forEach((sp, i) => { if ((sp.prio ?? i) > (specs[w].prio ?? w)) w = i; });
        specs.splice(w, 1);
      }
    }
    const need = specs.map(needOf);
    if (need.reduce((a, b) => a + b, 0) > nBars) {
      const e = new Error('TOO_MANY_LINES ' + nBars); e.code = 'TOO_MANY_LINES'; throw e;
    }
    // spread the spare bars over the chapters (not the ladders, which take one beat per item)
    const give = need.slice();
    let spare = nBars - need.reduce((a, b) => a + b, 0), k = 0;
    const flex = specs.map((sp, i) => i).filter(i => specs[i].device !== 'ladder');
    while (spare > 0 && flex.length) { give[flex[k++ % flex.length]]++; spare--; }
    if (spare > 0) give[give.length - 1] += spare;
    const starts = [-Infinity, ...bars];                 // chapter boundaries on downbeats
    let b = 0;
    return specs.map((sp, i) => {
      const ch = { ...sp, startQ: i === 0 ? -Infinity : starts[b], endQ: Infinity };
      b += give[i];
      ch.endQ = b < starts.length ? starts[b] : Infinity;
      return ch;
    });
  }

  function decorateStory(slots, cuts, chapters, lines, fps, endFrame, hitAt, written) {
    const caps = [];
    const chOf = (q) => chapters.find(c => q >= c.startQ && q < c.endQ) || chapters[chapters.length - 1];
    let prev = null, idx = 0;
    slots.forEach((sl, k) => {
      const q = cuts[k].q, ch = chOf(q);
      if (ch !== prev) { idx = 0; prev = ch; ch.firstSlot = k; }
      sl.device = ch.device;
      const first = idx === 0;
      // the transition follows the song: a big hit flashes or whips, a soft beat melts (dissolve)
      const h = hitAt(q);
      const big = h >= 1.8, soft = h < 0.7;
      sl.trans = k === 0 ? 'fadein' : 'cut';
      if (k === 0) { /* fade in from black */ }
      else if (ch.device === 'hook') sl.trans = big ? 'flash' : 'dissolve';
      else if (ch.device === 'ladder') sl.trans = big && !first ? 'blur' : 'slide';
      else if (ch.device === 'eyes') { sl.trans = first || big ? 'flash' : soft ? 'dissolve' : 'cut'; }
      else if (ch.device === 'cards') sl.trans = first || big ? 'flash' : 'blur';
      else if (ch.device === 'panels') sl.trans = big ? 'flash' : 'cut';
      else if (ch.device === 'outro') sl.trans = big ? 'flash' : 'dissolve';
      if (ch.query) {
        sl.keyword = ch.query; sl.pinterest_query = pinterestQuery(ch.query); sl.pinterest_url = pinterestUrl(ch.query);
        sl.cards.forEach(cd => { cd.keyword = ch.query; });
      }
      if (ch.device === 'eyes') {
        const f = ch.focus || 'eyes';
        sl.layout = f === 'face' ? 'full' : f; sl.zoom = f === 'face' ? [1.0, 1.2] : [1.0, 1.14];
      }
      if (ch.device === 'panels') { sl.layout = 'panels'; sl.second = { keyword: ch.query2 || sl.keyword }; }
      if (sl.trans === 'dissolve' || sl.trans === 'slide') {
        const pf = k > 0 ? slots[k - 1].frames : 0;
        sl.trans_frames = Math.max(2, Math.min(sl.trans === 'slide' ? 5 : 6, Math.floor(pf / 2), Math.floor(sl.frames / 2)));
        if (k === 0 || pf < 4) sl.trans = 'cut';
      }
      if (sl.trans === 'fadein' || sl.trans === 'flash') sl.trans_frames = Math.max(2, Math.min(7, sl.frames - 1));
      if (k === slots.length - 1) sl.zoom = sl.zoom || [1.0, 1.1];
      // captions: the chapter's line, the ladder's item for this beat, or the panel pair
      if (ch.device === 'ladder' && ch.items) {
        const item = ch.items[Math.min(idx, ch.items.length - 1)];
        caps.push({ content: item, pos: 'low', start_frame: sl.start_frame, end_frame: sl.end_frame });
      } else if (ch.device === 'panels' && ch.pair && ch.pair.length === 2) {
        caps.push({ content: ch.pair[0], pos: 'panel_top', start_frame: sl.start_frame, end_frame: sl.end_frame });
        caps.push({ content: ch.pair[1], pos: 'panel_bottom', start_frame: sl.start_frame, end_frame: sl.end_frame });
      } else if (ch.line && first) {
        const last = slots.reduce((e, s2, j) => (chOf(cuts[j].q) === ch ? s2.end_frame : e), sl.end_frame);
        caps.push({ content: ch.line, pos: 'low', start_frame: sl.start_frame, end_frame: last });
      }
      idx++;
    });
    // merge consecutive identical captions (a ladder's last item held over several beats)
    const out = [], lastByPos = {};
    caps.forEach(c => {
      const l = lastByPos[c.pos];
      if (l && l.content === c.content && l.end_frame === c.start_frame) l.end_frame = c.end_frame;
      else { const n = { ...c }; out.push(n); lastByPos[c.pos] = n; }
    });
    return lines.length || written ? out : [];
  }

  function decorateDissolve(slots, cuts, beats, fps, rand, hitAt) {
    let bar = 0;
    slots.forEach((sl, k) => {
      if (k === 0) { sl.trans = 'fadein'; sl.trans_frames = Math.max(2, Math.min(8, sl.frames - 1)); return; }
      const pf = slots[k - 1].frames;
      if (cuts[k].kind === 'downbeat') bar++;
      if (cuts[k].kind === 'downbeat' && bar % 2 === 0 && hitAt(cuts[k].q) >= 1.2) sl.trans = 'dip';
      else if (pf >= 6 && sl.frames >= 6) sl.trans = 'dissolve';
      else sl.trans = 'cut';
      sl.trans_frames = sl.trans === 'dip' ? Math.max(2, Math.min(6, sl.frames - 1))
        : Math.max(2, Math.min(7, Math.floor(pf / 2), Math.floor(sl.frames / 2)));
    });
    slots[slots.length - 1].zoom = [1.0, 1.12];
  }

  /**
   * buildPlan({ analysis, type, keywords, fps=30, targetSeconds, fadeSeconds=2, text, textStyle='normal', seed=1 })
   * Returns a plan whose slots tile the timeline with no gaps. Every slot boundary and every card
   * appearance is a beat / half-beat / quarter-beat of the track, quantised to the nearest video frame.
   */
  function buildPlan(o) {
    const { fps = 30, seed = 1 } = o;
    let analysis = o.analysis;
    // analysis.drops may be detectDrops' whole result ({ drops, intro }) or its drops list (+ analysis.intro)
    if (analysis && analysis.drops && !Array.isArray(analysis.drops)) analysis = { ...analysis, drops: analysis.drops.drops || [], loose: analysis.drops.loose || analysis.loose || [], intro: analysis.drops.intro || analysis.intro || null };
    const startOnFirstBeat = o.start === 'beat';
    // no type -> overlay (the default style); an unknown type is an error, never quietly another style
    if (o.type != null && !EDIT_TYPES[o.type]) throw new Error('Unknown edit type "' + o.type + '". Available: ' + Object.keys(EDIT_TYPES).join(', '));
    const type = o.type || 'overlay';
    // Overlay cards come with the Overlay style (and its overlay / muse / versus / rapid types) on EVERY song, any
    // tempo (user, 2026-12-15: the tempo rule is gone). Where they go is decided by the song: cards only on its best
    // beats (hitAt below). Styles without cards of their own (Basic, Genetics, Dissolve) get none.
    // o.overlays (what the customer asked for, in the notes or through an inspiration edit) wins:
    // 'heavy' = card stacks on every bar, 'normal' = the type's own cards, 'none' = no cards.
    const baseHasCards = !!(EDIT_TYPES[type].intro || EDIT_TYPES[type].midCards);
    const overlayMode = o.overlays === 'heavy' || o.overlays === 'normal' || o.overlays === 'none' ? o.overlays
      : (baseHasCards ? 'normal' : 'none');
    const overlayCards = overlayMode !== 'none';
    const base = EDIT_TYPES[type];
    const T = overlayMode === 'none' ? { ...base, intro: false, midCards: false }
      : overlayMode === 'heavy' ? { ...base, intro: true, midCards: true, everyBar: true } : base;
    const storyKws = o.story && o.story.chapters ? [...new Set(o.story.chapters.flatMap(c => [c.query, c.query2]).filter(Boolean))] : null;
    const { clean, rejected } = validateKeywords(storyKws && type === 'genetics' ? storyKws : (o.keywords || []));
    if (!clean.length) throw new Error('No valid keywords. Allowed: ' + KEYWORDS.join(', '));
    const beats = analysis.beats, halves = analysis.halfBeats, P = analysis.period;
    if (beats.length < 4) throw new Error('Track too short or no beat found');
    const textStyle = o.textStyle || 'normal';
    if (o.text && !TEXT_STYLES[textStyle]) throw new Error('Unknown text style "' + textStyle + '". Available: ' + Object.keys(TEXT_STYLES).join(', '));

    const audioStart = startOnFirstBeat ? beats[0].t : 0;
    const target = Math.min(o.targetSeconds || Infinity, analysis.duration - audioStart); // default: whole song
    const endT = audioStart + target;
    const frameOf = (t) => Math.round((t - audioStart) * fps);
    const endFrame = Math.round(target * fps);
    const minFrames = 4;                                     // shortest clip / card: 4 frames (0.13 s @30)

    // time of grid position q, in quarter beats from beat 0 (beats and half-beats are snapped to the
    // track's transients; quarters sit midway between them)
    const beatT = (i) => (i < beats.length ? beats[i].t : beats[beats.length - 1].t + (i - beats.length + 1) * P);
    const halfT = (i) => (halves[i] ? halves[i].t : beatT(i) + P / 2);
    const quarters = analysis.quarterBeats || [];
    const tGrid = (q) => {
      const i = Math.floor(q / 4), k = q - 4 * i;
      if (k === 0) return beatT(i);
      if (k === 2) return halfT(i);
      const qb = quarters[2 * i + (k === 1 ? 0 : 1)];
      const mid = k === 1 ? (beatT(i) + halfT(i)) / 2 : (halfT(i) + beatT(i + 1)) / 2;
      return qb && Math.abs(qb.t - mid) < P / 8 ? qb.t : mid;
    };
    // ---- the song's real drum hits (analysis.hits, engine detectHits). Hit mode (Overlay family + Basic, user
    // 2026-12-15 "you missed half the beats"): every strong hit gets a cut or a card, exactly on the hit. Each hit is
    // put on its nearest 16th-note position of the beat grid (within 60 ms), and that position takes the hit's time.
    // every style, every song the customer brings (user rule 2026-12-15: "make the beats a rule")
    const hitMode = !!(analysis.hits && analysis.hits.length);
    const HIT_MIN = 0;                                       // EVERY hit the song has, weak ones too (user 2026-12-15: "hit every single beat even the weak beats")
    const REQ = new Map();                                   // q -> hit strength
    const hitTime = new Map();                               // q -> the hit's exact time
    let hitsOffGrid = 0;
    if (hitMode) {
      const endTq = endT - 4 / fps;
      const qOf = (t) => {                                   // nearest 16th position to time t
        let i = 0; while (i + 1 < beats.length && beats[i + 1].t <= t) i++;
        let bq = null, bd = Infinity;
        for (let q = 4 * Math.max(0, i - 1); q <= 4 * (i + 2); q++) { const d = Math.abs(tGrid(q) - t); if (d < bd) { bd = d; bq = q; } }
        return bq;   // no distance limit: the grid is only an index, the cut goes on the hit's own time
      };
      // every hit gets its own slot, also off the tempo grid (triplets, swing, a wrong tempo guess): taken by a
      // neighbour hit -> the next free 16th in the right order; never dropped
      // a drop on a bass onset the hit detector missed is a hit too (non-genetics: genetics stays as it was)
      const addedHits = type === 'genetics' ? [] : [...(analysis.drops || []), ...(analysis.loose || [])].filter(d => d.added).map(d => ({ t: d.t, strength: d.strength }));
      const hs = [...analysis.hits, ...addedHits].filter(h => h.strength >= HIT_MIN && h.t - audioStart >= minFrames / fps && h.t < endTq)
        .sort((a, b) => a.t - b.t);
      for (const h of hs) {
        let q = qOf(h.t);
        if (q === null) { hitsOffGrid++; continue; }
        const lastQ = REQ.size ? Math.max(...REQ.keys()) : -Infinity;
        if (q <= lastQ) q = lastQ + 1;                         // keep hits in time order, one slot each
        if (Math.abs(tGrid(q) - h.t) > 0.06) hitsOffGrid++;    // counted (info only): off the 16th grid
        REQ.set(q, h.strength); hitTime.set(q, h.t);
      }
    }
    const tAt = (q) => (hitTime.has(q) ? hitTime.get(q) : tGrid(q));
    const kindAt = (q) => (q % 4 === 0 ? (beats[q / 4] && beats[q / 4].downbeat ? 'downbeat' : 'beat') : q % 2 === 0 ? 'half' : 'quarter');
    if (hitMode) {   // hits closer than the shortest clip (a flam, a roll) count as one: the stronger stays
      const qs = [...REQ.keys()].sort((a, b) => a - b);
      // a drop's hit always stays (the drop's hard cut goes on it); genetics unchanged
      const dropTs = type === 'genetics' ? [] : [...(analysis.drops || []), ...(analysis.loose || [])].map(d => d.t);
      const rank = (q) => REQ.get(q) + (dropTs.some(t => Math.abs(t - tAt(q)) < 0.003) ? 1000 : 0);
      let prev = null;
      for (const q of qs) {
        if (prev !== null && frameOf(tAt(q)) - frameOf(tAt(prev)) < minFrames) {
          if (rank(q) > rank(prev)) { REQ.delete(prev); hitTime.delete(prev); prev = q; } else { REQ.delete(q); hitTime.delete(q); }
          continue;
        }
        prev = q;
      }
    }
    const lastCutT = endT - 4 / fps;                         // every beat gets a cut, unless it is in the last 4 frames
    // ALLQ = every real hit (cards and peel-offs may use any of them); REQ is cut down below to the hits that get a cut
    const ALLQ = new Map(REQ);
    // the song's clear drops always get a cut, in every style (the drop is a hard cut to a new clip)
    const dropQs = new Set();
    const selectOn = hitMode && type !== 'genetics';   // genetics is left as it was (customer 2026-12-18)
    if (selectOn) {
      for (const d of [...(analysis.drops || []), ...(analysis.loose || [])]) {
        if (d.t - audioStart < minFrames / fps || d.t >= lastCutT) continue;
        let b = null, bd = 0.12;
        for (const q of ALLQ.keys()) { const dd = Math.abs(tAt(q) - d.t); if (dd <= bd) { bd = dd; b = q; } }
        if (b != null) dropQs.add(b);
      }
    }

    // unit in quarter beats
    const autoQ = P <= 0.56 ? 4 : 2;
    // every beat is hit: a clip never spans more than one beat (except the 2-beat card moment, whose cards land on the beats)
    let unitQ = T.unit === 'fast' ? Math.max(1, autoQ / 2) : T.unit === 'slow' || T.unit === 'beat' ? 4 : autoQ;
    if (o.pace === 'fast') unitQ = Math.max(1, unitQ / 2);          // notes: "faster cuts" on the new styles
    const burstOn = T.burst && o.pace !== 'slow';                    // notes: "slower cuts" = no extra half-beat cuts
    const cardQ = P / 2 <= 0.3 ? 2 : 1;                      // card cadence: ~0.19-0.3 s like ref #1
    const downIdx = beats.findIndex(b => b.downbeat);
    const isPhraseStart = (i) => beats[i] && beats[i].downbeat && (i - downIdx) % 16 === 0;
    const isFlurryBeat = (i) => isPhraseStart(i + 1) || isPhraseStart(i + 2);

    const rand = rng(seed);

    // ---- the song's hits. Overlays follow the music (user rule 2026-12-14): a card only appears on a beat or half
    // beat where THIS song has a real hit, judged against the song's own median beat strength, never on a fixed grid.
    const medS = median(beats.map(b => b.strength)) || 1;
    const hitAt = (q) => {
      if (q % 4 === 0) return beats[q / 4] ? beats[q / 4].strength / medS : 0;
      if (q % 2 === 0) { const h = halves[(q - 2) / 4]; return h ? h.strength / medS : 0; }
      return 0;
    };
    const heavy = overlayMode === 'heavy';
    // Cards only on THIS song's best beats (user, 2026-12-15: cards on random beats don't feel immersive). The bars
    // come from the song's own hits (every beat and half beat, against its median beat): a card needs a hit in the
    // song's top quarter (top 40% for "lots of overlays"), a pop one in its top 10%.
    const allHits = [...beats.map(b => b.strength / medS), ...halves.map(h => h.strength / medS)].sort((p, q) => p - q);
    const pct = (f) => (allHits.length ? allHits[Math.min(allHits.length - 1, Math.floor(f * (allHits.length - 1)))] : 1);
    const CARD_HIT = heavy ? Math.max(0.85, pct(0.6)) : Math.max(1.0, pct(0.75));   // one of the song's best beats
    const ACCENT = heavy ? Math.max(1.2, pct(0.75)) : Math.max(1.35, pct(0.8));       // an accent: a bar worth a card moment
    const BIG = Math.max(1.4, pct(0.85));                                            // a big isolated hit: a single card pop

    // ---- 1) intro: base clip + card stack (ref #1)
    let bodyStartQ = 0, introCards = [], introClearQ = null;
    // Overlay family (user rule 2026-12-15): card STACKS on the song's runs of best beats replace the old fixed intro
    // stack / mid-song moment / pops. The clip behind a stack stays the same while a card lands on every best beat and
    // (sets: at most MAX_CARDS cards, at most MAX_SETS sets a video, on the best hits only, placed by the song.)
    const useStacks = T.style !== 'genetics' && !!(T.intro || T.midCards || T.everyBar);
    const MAX_CARDS = 3, MAX_SETS = 2;   // user rule 2026-12-18: a card set has at most 3 cards, a video at most 2 sets
    if (T.intro && !useStacks) {
      // intro ends on the first downbeat 1.6-3.2 s in (else the first beat after 1.8 s)
      let e = beats.findIndex(b => b.downbeat && b.t - audioStart >= 1.6 && b.t - audioStart <= 3.2);
      if (e < 0) e = beats.findIndex(b => b.t - audioStart >= 1.8);
      if (e >= 3 && beatT(e) < lastCutT) {
        let q0 = 0;
        while (frameOf(tAt(q0)) < minFrames) q0 += 2;        // base alone until the first beat / half beat (>= 4 frames)
        // cards only on the song's BEST beats (user, 2026-12-15): the stack runs while the beats are strong hits and
        // ends at the first weak beat: the cards clear on that beat and the body's first cut is on the next one,
        // so every beat still gets a change on screen
        const w = beats.findIndex((b, i) => 4 * i >= q0 && i < e && hitAt(4 * i) < CARD_HIT);
        if (w >= 0) e = w + 1;
        bodyStartQ = 4 * e;
        introClearQ = w >= 0 ? 4 * w : 4 * (e - 1) + (P > 0.6 ? 2 : 0);   // base alone for the last beat (half beat if slow)
        // a card on every strong beat and on every half beat where the song hits as hard
        for (let q = q0; q < introClearQ; q += 2) if (hitAt(q) >= CARD_HIT) introCards.push(q);
        if (introCards.length < 2 || bodyStartQ < 8 || beatT(e) >= lastCutT) {   // no strong hits to stack on: no intro
          bodyStartQ = 0; introCards = []; introClearQ = null;
        }
      }
    }

    // ---- 2) body cuts
    const bodyCuts = [];
    if (bodyStartQ === 0) {
      // no intro: first cut on beat 1, a pickup clip covers the audio before it if it is >= half a beat
      bodyCuts.push(0);
    } else bodyCuts.push(bodyStartQ);
    // card moments: a 2-beat base clip with cards stacked on it on the half beats (ref #1 mid-song moment)
    const cardMoments = new Set();
    // pops: a single card over the face on a big isolated hit; the base clip starts on the beat before and holds 2 beats
    const pops = new Set();
    // genetics chapters (story edit): which device runs where
    let chapters = null;
    if (T.style === 'genetics') {
      chapters = storyChapters(o, beats, bodyStartQ, lastCutT, P, overlayCards);
      chapters.forEach(ch => {
        if (ch.device !== 'cards') return;
        for (let i = ch.startQ / 4; i < ch.endQ / 4; i++) {
          if (beats[i] && beats[i].downbeat && 4 * i >= ch.startQ && 4 * i + 8 <= ch.endQ && beats[i].t + 2 * P < lastCutT) cardMoments.add(4 * i);
        }
      });
    } else {
      // a card moment needs an accent on its downbeat and at least one more hit inside its 2 beats
      const qualifies = (i) => beats[i].downbeat && 4 * i >= bodyStartQ && beats[i].t + 2 * P < lastCutT
        && hitAt(4 * i) >= ACCENT && [2, 4, 6].some(d => hitAt(4 * i + d) >= CARD_HIT);
      const good = beats.map((b, i) => i).filter(qualifies);
      if (T.everyBar) {
        good.forEach(i => cardMoments.add(4 * i));                       // heavy: every bar where the song hits
      } else if (T.midCards && good.length) {
        // the qualifying bar nearest 55% of the song
        const want = audioStart + 0.55 * target;
        const best = good.reduce((a, i) => (Math.abs(beats[i].t - want) < Math.abs(beats[a].t - want) ? i : a), good[0]);
        cardMoments.add(4 * best);
      }
      if (T.everyBar || T.midCards) {
        // pops on big hits that fall on an off beat (not a downbeat) and outside any moment
        const inMoment = (q) => [...cardMoments].some(m => q >= m && q < m + 8);
        let n = 0;
        beats.forEach((b, i) => {
          const q = 4 * i;
          // any of the song's biggest hits, downbeats too (a downbeat that is already a card moment is skipped below)
          if (cardMoments.has(q) || hitAt(q) < BIG || q - 4 < bodyStartQ || b.t + P >= lastCutT) return;
          if (inMoment(q) || inMoment(q - 4) || inMoment(q + 3) || pops.has(q - 4) || pops.has(q + 4) || pops.has(q - 8)) return;
          if (!T.everyBar && n >= Math.max(3, Math.round(target / 4))) return;   // about one pop every 4 s at most
          if (beats[i - 1] && beats[i - 1].downbeat && cardMoments.has(q - 4)) return;
          pops.add(q - 4); n++;
        });
      }
    }
    // ---- stacks: runs of best beats. stacks: base cut q -> { cards: [q...], end: q where normal cuts resume }
    const stacks = new Map();
    let pickupStack = null;   // a card set that starts with the video: the pickup clip (before the first cut) is its base
    let cutMinShot = null;
    if (useStacks && hitMode) {
      // CARD SETS (customer, confirmed 2026-12-18 after the 5 reference edits): a set lives in the stretch right BEFORE
      // a big drop (intro, break, build: where the bass is gone), on ONE held base clip; cards ghost in on real hits and
      // stack, peel back off in reverse, and the drop itself is a hard cut to a new clip. Never a card on the drop.
      // At most MAX_SETS sets, MAX_CARDS cards each, biggest drops first (planCardSets).
      cardMoments.clear(); pops.clear();
      const allHits = [...ALLQ.keys()].map(q => ({ q, t: tAt(q), strength: ALLQ.get(q) }));
      const qAtT = (t) => { let b = null, bd = 0.12; for (const h of allHits) { const d = Math.abs(h.t - t); if (d <= bd) { bd = d; b = h.q; } } return b; };
      const sets = planCardSets(allHits, (analysis.drops || []).filter(d => d.t >= audioStart), analysis.intro && analysis.intro.t >= audioStart ? analysis.intro : null,
        { start: audioStart, end: endT, maxSets: MAX_SETS, maxCards: MAX_CARDS, loose: analysis.loose || [] });
      for (const s of sets) {
        const dq = qAtT(s.drop), bq = s.base == null ? null : qAtT(s.base);
        if (dq == null || (s.base != null && bq == null)) continue;
        const cards = s.cards.map(qAtT), ends = s.ends.map(e => (e == null ? null : qAtT(e)));
        if (cards.some(c => c == null)) continue;
        const st = { cards, ends, end: dq, drop: s.drop, kind: s.kind };
        if (bq == null) pickupStack = st; else stacks.set(bq, st);
        dropQs.add(dq);
      }
      if (pickupStack) bodyCuts[0] = pickupStack.end;
    } else if (useStacks) {
      // no hits found in the song: no good beats to put cards on
      cardMoments.clear(); pops.clear();
    }
    const nextMoment = (q) => { let m = null; for (const c of [...cardMoments, ...pops, ...stacks.keys()]) if (c > q && (m === null || c < m)) m = c; return m; };
    let q = bodyCuts[0];
    while (true) {
      const i = Math.floor(q / 4);
      let step = unitQ;
      if (stacks.has(q)) step = stacks.get(q).end - q;        // a stack: one clip until its run of best beats ends
      else if (cardMoments.has(q) || pops.has(q)) step = 8;   // card moment / pop: 2 beats
      else if (T.flurry && isFlurryBeat(i)) step = Math.max(1, unitQ / 2);
      // never step over a card moment
      const nm = nextMoment(q);
      if (nm != null && q + step > nm) step = nm - q;
      if (burstOn && !stacks.has(q) && unitQ === 4 && step === 4 && q % 4 === 0 && halves[i] && halves[i].hit && !(beats[i] && beats[i].downbeat)) {
        if (tAt(q + 2) < lastCutT) bodyCuts.push(q + 2);
      }
      q += step;
      if (tAt(q) >= lastCutT) break;
      bodyCuts.push(q);
    }

    if (hitMode) {
      // hit mode (customer 2026-12-18, 5 reference edits): cuts on the song's STRONG hits only, the way a skilled editor
      // cuts (selectCuts: strongest first, no shot shorter than about a beat, none longer than ~1.6 s), always a cut on a
      // drop, nothing inside a card set's held base clip (its cards take those hits)
      const holds = [...stacks].map(([b, st]) => [tAt(b), tAt(st.end)]);
      if (pickupStack) holds.push([audioStart - 1, tAt(pickupStack.end)]);
      const heldQ = (q) => holds.some(([a, e]) => tAt(q) > a + 1e-6 && tAt(q) < e - 1e-6);
      const forced = [...dropQs, ...stacks.keys(), ...[...stacks.values()].map(st => st.end), ...(pickupStack ? [pickupStack.end] : [])]
        .filter(q => !heldQ(q)).map(tAt);
      const pool = [...ALLQ.keys()].map(q => ({ q, t: tAt(q), strength: ALLQ.get(q) }));
      if (selectOn) {
        const pick = selectCuts(pool, { period: P, duration: endT, forced, holds, t0: audioStart, from: audioStart + minFrames / fps, to: lastCutT });
        cutMinShot = pick.minShot;
        const chosenT = new Set(pick.times);
        for (const q of [...REQ.keys()]) if (!chosenT.has(tAt(q))) REQ.delete(q);
      }
      const set = new Set();
      for (const q of REQ.keys()) if (tAt(q) < lastCutT && !heldQ(q)) set.add(q);
      for (const [b, st] of stacks) { set.add(b); if (tAt(st.end) < lastCutT) set.add(st.end); }
      if (pickupStack && tAt(pickupStack.end) < lastCutT) set.add(pickupStack.end);
      bodyCuts.length = 0;
      bodyCuts.push(...[...set].sort((a, b) => a - b));
      if (!bodyCuts.length) bodyCuts.push(0);
    }
    // ---- 3) frames, de-duplicate, enforce minimum length
    let cuts = [...new Set(bodyCuts)].sort((x, y) => x - y).map(q => ({ q, t: tAt(q), kind: kindAt(q), frame: frameOf(tAt(q)) }));
    const kept = [];
    for (const c of cuts) {
      if (endFrame - c.frame < minFrames) continue;
      const last = kept[kept.length - 1];
      if (last && c.frame - last.frame < minFrames) {
        // too close: a beat always wins over a half / quarter cut; in hit mode a strong hit wins (the stronger one),
        // and a stack's base or end is never dropped
        const pr = (x) => (stacks.has(x.q) || [...stacks.values()].some(st => st.end === x.q) || (pickupStack && pickupStack.end === x.q) ? 99
          : hitMode && REQ.has(x.q) ? 2 + REQ.get(x.q) : x.q % 4 === 0 ? 1 : 0);
        const better = hitMode ? pr(c) > pr(last) : (c.q % 4 === 0 && last.q % 4 !== 0);
        if (better && (kept.length < 2 || c.frame - kept[kept.length - 2].frame >= minFrames)) kept[kept.length - 1] = c;
        continue;
      }
      kept.push(c);
    }
    cuts = kept;
    if (T.intro && bodyStartQ > 0) {
      cuts.unshift({ q: 0, t: audioStart, kind: 'intro', frame: 0 });
    } else {
      cuts[0] = { ...cuts[0] };
      // a pickup clip before the first cut; in hit mode the first cut is the song's first hit (never moved to frame 0)
      const firstF = hitMode && cuts.length ? cuts[0].frame : frameOf(beats[0].t);
      if (!startOnFirstBeat && firstF >= minFrames) cuts.unshift({ q: -1, t: audioStart, kind: 'pickup', frame: 0 });
      else cuts[0].frame = 0;
    }

    // ---- 4) assign keywords, shots, cards
    const groups = { m: clean.filter(k => KEYWORD_GROUP[k] !== 'f'), f: clean.filter(k => KEYWORD_GROUP[k] !== 'm') };
    if (!groups.m.length) groups.m = clean; if (!groups.f.length) groups.f = clean;
    const counters = { all: 0, m: 0, f: 0 };
    let parity = 0;
    const nextKw = () => {
      if (T.singleSubject) return clean[0];
      if (T.alternate) { const g = (parity++ % 2 === 0) ? 'm' : 'f'; return groups[g][counters[g]++ % groups[g].length]; }
      return clean[counters.all++ % clean.length];
    };
    let shotPtr = Math.floor(rand() * SHOT_CYCLE.length);
    let sign = rand() < 0.5 ? -1 : 1;
    const makeCard = (cq, endQframe) => {
      sign = -sign;
      const t = tAt(cq);
      return {
        keyword: nextKw(),
        cut_on: kindAt(cq),
        audio_time: +t.toFixed(4),
        start_frame: frameOf(t),
        end_frame: endQframe,
        angle: +(sign * (4 + rand() * 9)).toFixed(1),          // tilted 4-13 degrees, alternating
        // position varies, but the card always sits over the person's face: the base clip is cropped with the face at
        // the square's centre (x 0.5, y ~0.54) and a card's half width is >= 0.31, so the face stays under the card
        dx: +((rand() - 0.5) * 0.22).toFixed(3),              // offset, fraction of the square (+-0.11)
        dy: +((rand() - 0.5) * 0.12 - 0.03).toFixed(3),       // card centre y 0.36-0.48
        scale: +(0.62 + rand() * 0.12).toFixed(3),            // card width, fraction of the square
        hit: +(hitMode && ALLQ.has(cq) ? ALLQ.get(cq) : hitAt(cq)).toFixed(2),   // the song's hit strength where the card lands
      };
    };
    const cardOk = (cq) => !hitMode || ALLQ.has(cq);  // hit mode: a card only ever lands on a real hit
    const slots = cuts.map((c, k) => {
      const startFrame = c.frame, nextFrame = k + 1 < cuts.length ? cuts[k + 1].frame : endFrame;
      const kw = nextKw();
      const hero = c.kind === 'downbeat' || c.kind === 'intro';
      const shotKey = hero ? 'hero' : SHOT_CYCLE[(shotPtr++) % SHOT_CYCLE.length];
      const slot = {
        slot: k + 1, keyword: kw, pinterest_query: pinterestQuery(kw), pinterest_url: pinterestUrl(kw),
        cut_on: c.kind, beat_index: c.q >= 0 ? c.q / 4 : -1, audio_time: +c.t.toFixed(4),
        start_frame: startFrame, end_frame: nextFrame, frames: nextFrame - startFrame,
        start_s: +(startFrame / fps).toFixed(4), dur_s: +((nextFrame - startFrame) / fps).toFixed(4),
        shot: shotKey, directive: SHOTS[shotKey], cards: [],
      };
      if (c.kind === 'intro') {
        const clearF = frameOf(tAt(introClearQ));
        let last = -99;
        for (const cq of introCards) {
          if (!cardOk(cq)) continue;
          const f = frameOf(tAt(cq));
          if (f - last < minFrames || clearF - f < minFrames) continue;
          slot.cards.push(makeCard(cq, clearF)); last = f;
        }
        slot.intro_clear_frame = clearF;
      } else if ((c.kind === 'pickup' && pickupStack) || stacks.has(c.q)) {
        const st = c.kind === 'pickup' ? pickupStack : stacks.get(c.q);
        // pre-drop set: the base clip is held to the drop; each card ghosts in on its hit and stacks; it peels back off
        // on its own hit (the top card first) or clears with the hard cut on the drop (nextFrame = the drop frame)
        let last = startFrame;
        st.cards.forEach((cq, i) => {
          if (!cardOk(cq)) return;
          const f = frameOf(tAt(cq));
          let e = st.ends && st.ends[i] != null ? frameOf(tAt(st.ends[i])) : nextFrame;
          if (e > nextFrame) e = nextFrame;
          if (f - last < minFrames || e - f < minFrames) return;
          const card = makeCard(cq, e);
          if (e < nextFrame) card.peel_on = +tAt(st.ends[i]).toFixed(4);
          slot.cards.push(card); last = f;
        });
        // the peel order must stay reverse (a lower card never leaves before the one on top of it)
        for (let i = slot.cards.length - 2; i >= 0; i--) if (slot.cards[i].end_frame < slot.cards[i + 1].end_frame) slot.cards[i].end_frame = slot.cards[i + 1].end_frame;
        slot.overlay = 'stack';
        slot.drop_frame = nextFrame;
      } else if (cardMoments.has(c.q)) {
        // the middle beat always gets a card (every beat is hit); the half beats only where the song hits
        let last = startFrame;
        for (let cq = c.q + (hitMode ? 1 : 2); cq < c.q + 8 && slot.cards.length < 3; cq += hitMode ? 1 : 2) {
          if (hitMode ? !ALLQ.has(cq) : (cq !== c.q + 4 && hitAt(cq) < CARD_HIT)) continue;
          const f = frameOf(tAt(cq));
          if (f - last < minFrames || nextFrame - f < minFrames) continue;
          const card = makeCard(cq, nextFrame);
          if (T.style === 'genetics' && slot.cards.length % 2 === 0) { card.mode = 'eyestrip'; card.scale = +(card.scale + 0.12).toFixed(3); }
          slot.cards.push(card); last = f;
        }
        slot.overlay = 'stack';
      } else if (pops.has(c.q)) {
        const f = frameOf(tAt(c.q + 4));
        if (cardOk(c.q + 4) && f - startFrame >= minFrames && nextFrame - f >= minFrames) slot.cards.push(makeCard(c.q + 4, nextFrame));
        slot.overlay = 'pop';
      }
      return slot;
    });

    // ---- per-slot transitions and layouts (overlay family + the new styles)
    let captions = null;
    const capLines = o.text && String(o.text).trim() ? String(o.text).replace(/\r/g, '').split('\n').map(l => l.trim()).filter(Boolean) : [];
    if (T.transition === 'blur') {
      // overlay family, like the gio edit: hard hits come in with a soft ghosted defocus (render ghost_in, no
      // streaks, no shake); soft beats melt in (ghost double exposure). Decided per cut from the customer's song.
      slots.forEach((sl, k) => {
        if (k === 0) return;
        const q = cuts[k].q;
        const hs = hitMode ? (ALLQ.has(q) ? ALLQ.get(q) : 0) : hitAt(q);
        const soft = hs > 0 && hs < 0.6 && sl.frames >= 8 && slots[k - 1].frames >= 8 && !sl.cards.length;
        if (soft) { sl.trans = 'dissolve'; sl.trans_frames = Math.min(5, Math.floor(slots[k - 1].frames / 2), Math.floor(sl.frames / 2)); }
      });
    } else if (T.style === 'dissolve') {
      decorateDissolve(slots, cuts, beats, fps, rand, hitAt);
    } else if (T.style === 'genetics') {
      captions = decorateStory(slots, cuts, chapters, capLines, fps, endFrame, hitAt, !!(o.story && o.story.chapters));
    }
    // the drop is a HARD cut to a new clip in every style (customer 2026-12-18): no dissolve / dip / ghost on it
    if (T.style !== 'genetics') {
      const dropF = new Set([...dropQs].map(q => frameOf(tAt(q))));
      slots.forEach((sl, k) => {
        if (k === 0 || !dropF.has(sl.start_frame)) return;
        sl.drop = true; sl.trans = 'cut'; sl.trans_frames = 0;
        // a drop on a bass onset the flux detector missed (detectDrops 'added'): still a real audible hit
        if ([...(analysis.drops || []), ...(analysis.loose || [])].some(d => d.added && Math.abs(d.t - cuts[k].t) < 0.003)) sl.bass_onset = true;
      });
    }

    // timing QA: every boundary and card start vs its beat-grid time (first boundary is the video start)
    const errs = [];
    cuts.forEach((c, k) => { if (k > 0) errs.push(Math.abs((c.frame / fps + audioStart) - c.t) * 1000); });
    slots.forEach(s => s.cards.forEach(cd => errs.push(Math.abs((cd.start_frame / fps + audioStart) - cd.audio_time) * 1000)));
    const cardCount = slots.reduce((n, s) => n + s.cards.length, 0);
    // coverage QA: every beat inside the video must have a cut, a card or the intro clear on its frame
    const hitFrames = new Set();
    slots.forEach((s, k) => { if (k > 0) hitFrames.add(s.start_frame); s.cards.forEach(c => hitFrames.add(c.start_frame)); if (s.intro_clear_frame != null) hitFrames.add(s.intro_clear_frame); });
    // in hit mode a beat with no hit inside a card stack is held (the stack's cards are on the hits around it)
    const heldF = [];
    slots.forEach(s => { if (s.overlay === 'stack') heldF.push([s.start_frame, s.end_frame]); });
    const isHeld = (f) => hitMode && heldF.some(([a, b]) => f > a && f < b);
    // hit mode: a beat is a beat when the song has a hit on it (a grid line with no sound is no beat to hit)
    const beatFrames = beats.filter((b, i) => frameOf(b.t) >= minFrames && b.t < lastCutT && !(hitMode && !REQ.has(4 * i)) && !(isHeld(frameOf(tAt(4 * i))) && !REQ.has(4 * i)))
      .map((b, i) => frameOf(tAt(beats.indexOf(b) * 4)));
    // hit mode: a beat with no drum hit, closer than the shortest clip to a hit that has its cut, is covered by that
    // cut (two cuts can't be that close; the audible hit wins). A beat WITH a hit always needs its own frame.
    const silentBeat = (f) => hitMode && ![...REQ.keys()].some(q => frameOf(tAt(q)) === f);
    const nearCut = (f) => [...REQ.keys()].some(q => { const g = frameOf(tAt(q)); return hitFrames.has(g) && Math.abs(g - f) < minFrames; });
    const missed = beatFrames.filter(f => !hitFrames.has(f) && !(silentBeat(f) && nearCut(f)));
    // hit QA: every strong drum hit of the song inside the video has a cut or a card on its frame
    const hitQFrames = [...REQ.keys()].map(q => frameOf(tAt(q))).filter(f => f >= minFrames && f < endFrame - 3).sort((a, b) => a - b);
    const hitsMissed = hitQFrames.filter(f => !hitFrames.has(f));
    // genetics: each line of the customer's text is a chapter caption (plan.captions); other styles: one text block
    const text = !captions && o.text && String(o.text).trim()
      ? { content: String(o.text).replace(/\r/g, '').trim(), style: textStyle, start_frame: 0, end_frame: endFrame }
      : null;
    if (captions) captions.forEach(c => { c.style = textStyle; });
    // GIFs needed for no repeats: a panel pair counts as its two clips
    const gifsNeeded = slots.reduce((n, sl) => n + 1 + (sl.second ? 1 : 0) + sl.cards.length, 0);
    const gifsByKw = {};
    const addKw = (k) => { gifsByKw[k] = (gifsByKw[k] || 0) + 1; };
    slots.forEach(sl => { addKw(sl.keyword); if (sl.second) addKw(sl.second.keyword); sl.cards.forEach(c => addKw(c.keyword)); });
    return {
      version: 2,
      edit_type: type,
      edit_type_label: T.label,
      keywords: clean,
      rejected_keywords: rejected,
      bpm: analysis.bpm,
      fps,
      canvas: { w: 1080, h: 1920, square: 1080, square_y: 420, bars: '#000000' },
      audio: { start_s: +audioStart.toFixed(4), duration_s: +(endFrame / fps).toFixed(4), fade_out_s: o.fadeSeconds == null ? 2 : o.fadeSeconds },
      transition: T.transition,
      end_fade_s: 0,   // the picture never fades: only the song fades out (audio.fade_out_s, 2 s) (user, 2026-12-15)
      text,
      captions: captions || undefined,
      chapters: chapters ? chapters.map(c => ({ device: c.device, line: c.line, start_s: c.startQ > 0 ? +(Math.max(0, tAt(c.startQ) - audioStart)).toFixed(2) : 0 })) : undefined,
      gifs_needed: gifsNeeded,
      gifs_by_keyword: gifsByKw,
      kw_fallback: (o.story && o.story.fallback) || {},
      story: o.story ? { request: o.story.request, source: o.story.source, topic: o.story.topic } : null,
      total_frames: endFrame,
      cut_count: slots.length - 1,
      overlay_cards: overlayCards,
      ...(type === 'genetics' ? {} : { drops: [...(analysis.drops || []), ...(analysis.loose || [])].map(d => ({ t: d.t, frame: frameOf(d.t), preStart: d.preStart, score: d.score, kind: d.kind, ...(d.added ? { added_hit: true } : {}) })),
      drop_frames: [...dropQs].map(q => frameOf(tAt(q))).sort((a, b) => a - b),
      card_sets: slots.filter(sl => sl.overlay === 'stack').map(sl => ({ base_frame: sl.start_frame, drop_frame: sl.end_frame,
        cards: sl.cards.map(c => [c.start_frame, c.end_frame]) })),
      cuts_per_s: +((slots.length - 1) / Math.max(0.1, target)).toFixed(2),
      min_shot_s: cutMinShot }),
      overlays: overlayMode,
      card_count: cardCount,
      clip_count: slots.length + cardCount + slots.filter(sl => sl.second).length,
      avg_clip_s: +(target / slots.length).toFixed(3),
      max_cut_error_ms: +Math.max(0, ...errs).toFixed(2),
      beats_in_video: beatFrames.length,
      beats_hit: beatFrames.length - missed.length,
      beats_missed_frames: missed,
      hits_in_video: hitQFrames.length,
      hits_hit: hitQFrames.length - hitsMissed.length,
      hits_missed_frames: hitsMissed,
      hits_off_grid: hitsOffGrid,
      rules: [
        'Clips sourced only from Pinterest GIF search; pin text must name the request',
        '1080x1920 canvas, each clip hard-cropped 1:1 centred on the face, 1080x1080 at y=420, black bars',
        'Every cut and every card lands on the listed frame (= beat / half / quarter beat); no gaps, no free frames',
        'Text only if the customer typed it, in the chosen text style',
      ],
      slots,
    };
  }

  const api = { STYLES, KEYWORDS, CATEGORY_POOLS, KEYWORD_GROUP, EDIT_TYPES, TEXT_STYLES, SHOTS, analyzeAudio, detectHits, detectDrops, selectCuts, planCardSets, buildPlan, validateKeywords, pinterestUrl, pinterestQuery };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.LooksEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
