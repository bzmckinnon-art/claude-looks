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
   *   transition   'blur': the first frame of every new clip / card is motion-blurred (whip-in, ref #1)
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
  };

  // Slowest tempo (beats per minute) that still counts as upbeat and high tempo: overlay cards are used only
  // at or above it (user rule, 2026-12-12).
  const OVERLAY_MIN_BPM = 115;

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
    const beats = [], halfBeats = [];
    for (let t = best.phase; t < duration - 0.05; t += P) {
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
    return { bpm: +best.bpm.toFixed(2), period: P, beats, halfBeats, duration };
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

  /**
   * buildPlan({ analysis, type, keywords, fps=30, targetSeconds, fadeSeconds=2, text, textStyle='normal', seed=1 })
   * Returns a plan whose slots tile the timeline with no gaps. Every slot boundary and every card
   * appearance is a beat / half-beat / quarter-beat of the track, quantised to the nearest video frame.
   */
  function buildPlan(o) {
    const { analysis, fps = 30, seed = 1 } = o;
    const startOnFirstBeat = o.start === 'beat';
    const type = EDIT_TYPES[o.type] ? o.type : 'overlay';
    // Overlay cards (intro stack + mid-song card moment) only on upbeat, high-tempo songs (user rule):
    // below OVERLAY_MIN_BPM every clip is full frame, whatever the edit type.
    // o.overlays (what the customer asked for, in the notes or through an inspiration edit) wins over the tempo rule:
    // 'heavy' = card stacks on every bar, 'normal' = the type's own cards, 'none' = no cards.
    const songBpm = 60 / analysis.period;
    const overlayMode = o.overlays === 'heavy' || o.overlays === 'normal' || o.overlays === 'none' ? o.overlays
      : (songBpm >= OVERLAY_MIN_BPM ? 'normal' : 'none');
    const overlayCards = overlayMode !== 'none';
    const base = EDIT_TYPES[type];
    const T = overlayMode === 'none' ? { ...base, intro: false, midCards: false }
      : overlayMode === 'heavy' ? { ...base, intro: true, midCards: true, everyBar: true } : base;
    const { clean, rejected } = validateKeywords(o.keywords || []);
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
    const tAt = (q) => {
      const i = Math.floor(q / 4), k = q - 4 * i;
      if (k === 0) return beatT(i);
      if (k === 2) return halfT(i);
      return k === 1 ? (beatT(i) + halfT(i)) / 2 : (halfT(i) + beatT(i + 1)) / 2;
    };
    const kindAt = (q) => (q % 4 === 0 ? (beats[q / 4] && beats[q / 4].downbeat ? 'downbeat' : 'beat') : q % 2 === 0 ? 'half' : 'quarter');
    const lastCutT = endT - 4 / fps;                         // every beat gets a cut, unless it is in the last 4 frames

    // unit in quarter beats
    const autoQ = P <= 0.56 ? 4 : 2;
    // every beat is hit: a clip never spans more than one beat (except the 2-beat card moment, whose cards land on the beats)
    const unitQ = T.unit === 'fast' ? Math.max(1, autoQ / 2) : T.unit === 'slow' ? 4 : autoQ;
    const cardQ = P / 2 <= 0.3 ? 2 : 1;                      // card cadence: ~0.19-0.3 s like ref #1
    const downIdx = beats.findIndex(b => b.downbeat);
    const isPhraseStart = (i) => beats[i] && beats[i].downbeat && (i - downIdx) % 16 === 0;
    const isFlurryBeat = (i) => isPhraseStart(i + 1) || isPhraseStart(i + 2);

    const rand = rng(seed);
    const events = [];                                        // {q, t, kind, role}

    // ---- 1) intro: base clip + card stack (ref #1)
    let bodyStartQ = 0, introCards = [], introClearQ = null;
    if (T.intro) {
      // intro ends on the first downbeat 1.6-3.2 s in (else the first beat after 1.8 s)
      let e = beats.findIndex(b => b.downbeat && b.t - audioStart >= 1.6 && b.t - audioStart <= 3.2);
      if (e < 0) e = beats.findIndex(b => b.t - audioStart >= 1.8);
      if (e >= 3 && beatT(e) < lastCutT) {
        bodyStartQ = 4 * e;
        introClearQ = 4 * (e - 1) + (P > 0.6 ? 2 : 0);       // base alone for the last beat (half beat if slow)
        let q0 = 0;
        while (frameOf(tAt(q0)) < minFrames) q0 += cardQ;    // base alone until the first beat / card step (>= 4 frames)
        for (let q = q0; q < introClearQ; q += cardQ) introCards.push(q);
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
    if (T.everyBar) {
      // heavy overlays: a card moment on every bar (each downbeat in the body with 2 beats left)
      beats.forEach((b, i) => { if (b.downbeat && 4 * i >= bodyStartQ && b.t + 2 * P < lastCutT) cardMoments.add(4 * i); });
    } else if (T.midCards) {
      // the downbeat nearest 55% of the song, inside the body
      const want = audioStart + 0.55 * target;
      let best = -1;
      beats.forEach((b, i) => { if (b.downbeat && 4 * i > bodyStartQ + 8 && b.t + 2 * P < lastCutT && (best < 0 || Math.abs(b.t - want) < Math.abs(beats[best].t - want))) best = i; });
      if (best >= 0) cardMoments.add(4 * best);
    }
    const nextMoment = (q) => { let m = null; for (const c of cardMoments) if (c > q && (m === null || c < m)) m = c; return m; };
    let q = bodyCuts[0];
    while (true) {
      const i = Math.floor(q / 4);
      let step = unitQ;
      if (cardMoments.has(q)) step = 8;                       // card moment: 2 beats
      else if (T.flurry && isFlurryBeat(i)) step = Math.max(1, unitQ / 2);
      // never step over a card moment
      const nm = nextMoment(q);
      if (nm != null && q + step > nm) step = nm - q;
      if (T.burst && unitQ === 4 && step === 4 && q % 4 === 0 && halves[i] && halves[i].hit && !(beats[i] && beats[i].downbeat)) {
        if (tAt(q + 2) < lastCutT) bodyCuts.push(q + 2);
      }
      q += step;
      if (tAt(q) >= lastCutT) break;
      bodyCuts.push(q);
    }

    // ---- 3) frames, de-duplicate, enforce minimum length
    let cuts = [...new Set(bodyCuts)].sort((x, y) => x - y).map(q => ({ q, t: tAt(q), kind: kindAt(q), frame: frameOf(tAt(q)) }));
    const kept = [];
    for (const c of cuts) {
      if (endFrame - c.frame < minFrames) continue;
      const last = kept[kept.length - 1];
      if (last && c.frame - last.frame < minFrames) {
        // too close: a beat always wins over a half / quarter cut
        if (c.q % 4 === 0 && last.q % 4 !== 0 && (kept.length < 2 || c.frame - kept[kept.length - 2].frame >= minFrames)) kept[kept.length - 1] = c;
        continue;
      }
      kept.push(c);
    }
    cuts = kept;
    if (T.intro && bodyStartQ > 0) {
      cuts.unshift({ q: 0, t: audioStart, kind: 'intro', frame: 0 });
    } else {
      cuts[0] = { ...cuts[0] };
      if (!startOnFirstBeat && frameOf(beats[0].t) >= minFrames) cuts.unshift({ q: -1, t: audioStart, kind: 'pickup', frame: 0 });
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
        dx: +((rand() - 0.5) * 0.16).toFixed(3),              // offset, fraction of the square
        dy: +((rand() - 0.5) * 0.10 - 0.04).toFixed(3),
        scale: +(0.66 + rand() * 0.08).toFixed(3),            // card width, fraction of the square
      };
    };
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
          const f = frameOf(tAt(cq));
          if (f - last < minFrames || clearF - f < minFrames) continue;
          slot.cards.push(makeCard(cq, clearF)); last = f;
        }
        slot.intro_clear_frame = clearF;
      } else if (cardMoments.has(c.q)) {
        let last = startFrame;
        for (let cq = c.q + 2; cq < c.q + 8 && slot.cards.length < 3; cq += 2) {   // a card every half beat
          const f = frameOf(tAt(cq));
          if (f - last < minFrames || nextFrame - f < minFrames) continue;
          slot.cards.push(makeCard(cq, nextFrame)); last = f;
        }
      }
      return slot;
    });

    // timing QA: every boundary and card start vs its beat-grid time (first boundary is the video start)
    const errs = [];
    cuts.forEach((c, k) => { if (k > 0) errs.push(Math.abs((c.frame / fps + audioStart) - c.t) * 1000); });
    slots.forEach(s => s.cards.forEach(cd => errs.push(Math.abs((cd.start_frame / fps + audioStart) - cd.audio_time) * 1000)));
    const cardCount = slots.reduce((n, s) => n + s.cards.length, 0);
    // coverage QA: every beat inside the video must have a cut, a card or the intro clear on its frame
    const hitFrames = new Set();
    slots.forEach((s, k) => { if (k > 0) hitFrames.add(s.start_frame); s.cards.forEach(c => hitFrames.add(c.start_frame)); if (s.intro_clear_frame != null) hitFrames.add(s.intro_clear_frame); });
    const beatFrames = beats.filter(b => frameOf(b.t) >= minFrames && b.t < lastCutT).map(b => frameOf(b.t));
    const missed = beatFrames.filter(f => !hitFrames.has(f));
    const text = o.text && String(o.text).trim()
      ? { content: String(o.text).replace(/\r/g, '').trim(), style: textStyle, start_frame: 0, end_frame: endFrame }
      : null;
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
      end_fade_s: 0.4,
      text,
      total_frames: endFrame,
      cut_count: slots.length - 1,
      overlay_cards: overlayCards,
      overlays: overlayMode,
      card_count: cardCount,
      clip_count: slots.length + cardCount,
      avg_clip_s: +(target / slots.length).toFixed(3),
      max_cut_error_ms: +Math.max(0, ...errs).toFixed(2),
      beats_in_video: beatFrames.length,
      beats_hit: beatFrames.length - missed.length,
      beats_missed_frames: missed,
      rules: [
        'Clips sourced only from Pinterest GIF search; pin text must name the request',
        '1080x1920 canvas, each clip hard-cropped 1:1 centred on the face, 1080x1080 at y=420, black bars',
        'Every cut and every card lands on the listed frame (= beat / half / quarter beat); no gaps, no free frames',
        'Text only if the customer typed it, in the chosen text style',
      ],
      slots,
    };
  }

  const api = { KEYWORDS, CATEGORY_POOLS, KEYWORD_GROUP, EDIT_TYPES, TEXT_STYLES, SHOTS, analyzeAudio, buildPlan, validateKeywords, pinterestUrl, pinterestQuery };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.LooksEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
