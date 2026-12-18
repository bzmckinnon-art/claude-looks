#!/usr/bin/env node
// Build a beat-locked edit plan from a sound + edit type + keywords.
// usage: node engine/plan.js --audio song.mp3 --category "pretty boy" [--type overlay] [--text "..."] [--text-style normal] [--seconds <default: whole song>] [--fade 2] [--fps 30] [--seed 1] [--out plans/x.json]
const { execFileSync } = require('child_process');
const fs = require('fs');
const E = require('./engine.js');

const args = {};
for (let i = 2; i < process.argv.length; i += 2) args[process.argv[i].replace(/^--/, '')] = process.argv[i + 1];
if (!args.audio) {
  console.error('usage: node engine/plan.js --audio <mp3> --type <' + Object.keys(E.EDIT_TYPES).join('|') +
    '> --category "<' + E.KEYWORDS.join(' | ') + '>" [--seconds <default: whole song>] [--fade 2] [--fps 30|60] [--text "on-screen text"] [--text-style normal] [--start pickup|beat] [--seed N] [--out file]');
  process.exit(2);
}
const sr = 44100;
// some phone / TikTok files carry an odd channel layout (e.g. LFE+LFE2) that ffmpeg cannot downmix: then read
// the first channel on its own
const decode = (af) => execFileSync('ffmpeg', ['-v', 'error', '-i', args.audio, ...af, '-ac', '1', '-ar', String(sr), '-f', 'f32le', '-'],
  { maxBuffer: 1 << 30, stdio: ['ignore', 'pipe', 'pipe'] });
let raw;
try { raw = decode([]); } catch (e) { raw = decode(['-af', 'pan=mono|c0=c0']); }
const samples = new Float32Array(raw.buffer, raw.byteOffset, raw.length / 4);

// --bpm N: the song's tempo is known (the customer wrote it, or it was measured): the beat grid is searched only
// around it (N +- 3), so an accent pattern can never be taken for the beat. Without it: the engine finds the tempo.
const analysisRaw = args.bpm ? E.analyzeAudio(samples, sr, { minBpm: +args.bpm - 3, maxBpm: +args.bpm + 3, preferLo: 0, preferHi: 999 })
  : E.analyzeAudio(samples, sr);
// the song's real drum hits: in hit mode (Overlay / Basic) every strong one gets a cut or a card
const hits = E.detectHits(samples, sr);
// the song's big drops (bass returns after a break / intro) and section starts: card sets go right BEFORE a drop,
// and every drop is a hard cut
const dd = E.detectDrops(samples, sr, hits);
// hiRise: each hit's snare / clap crack (2-5 kHz rise): the cut selection prefers hits that crack
const analysis = { ...analysisRaw, hits, drops: dd.drops, loose: dd.loose, intro: dd.intro, hiRise: E.hiRise(samples, sr, hits) };
if (args.bars) {   // how many one-bar story chapters this song has room for (story.py writes to fit)
  const bars = analysis.beats.filter(b => b.downbeat && b.t < analysis.duration - 2).length + 1;
  console.log(JSON.stringify({ bars, bpm: +(60 / analysis.period).toFixed(1), duration_s: +analysis.duration.toFixed(2) }));
  process.exit(0);
}
let plan;
try {
plan = E.buildPlan({
  analysis,
  type: args.type || 'overlay',
  text: args.text || '',
  textStyle: args['text-style'] || 'normal',
  keywords: (args.category || args.keywords || 'looksism').split(','),
  fps: +(args.fps || 30),
  targetSeconds: args.seconds ? +args.seconds : undefined,   // default: the whole song
  fadeSeconds: args.fade != null ? +args.fade : 2,
  seed: +(args.seed || 1),
  start: args.start || 'pickup',
  overlays: args.overlays,   // heavy | normal | none; default: the edit type's own cards (Overlay has them)
  pace: args.pace,           // fast | slow (notes "faster cuts" / "slower cuts" on the new styles)
  story: args.story ? JSON.parse(fs.readFileSync(args.story, 'utf8')) : null,   // genetics: engine/story.py output
});
} catch (e) { console.error(e.message); process.exit(1); }
plan.audio.file = args.audio;
if (args.transition === 'none' || args.transition === 'blur') {
  // notes "no blur / hard cuts / no transitions": every transition becomes a hard cut on the beat
  if (args.transition === 'none') plan.slots.forEach(sl => { if (sl.trans && sl.trans !== 'cut') { sl.trans = 'cut'; sl.trans_frames = 0; } });
  plan.transition = plan.transition === 'per-slot' && args.transition === 'blur' ? 'per-slot' : args.transition;
}
if (plan.rejected_keywords.length) console.error('Rejected (not in niche list):', plan.rejected_keywords.join(', '));
const out = args.out || `plans/plan_${plan.edit_type}_${Date.now()}.json`;
fs.writeFileSync(out, JSON.stringify(plan, null, 2));
console.log(`${out}: ${plan.bpm} BPM, ${plan.slots.length} clips + ${plan.card_count} cards (avg ${plan.avg_clip_s}s/clip), ${plan.cut_count} cuts, ` +
  `${plan.audio.duration_s}s @ ${plan.fps}fps, max cut error ${plan.max_cut_error_ms} ms, beats hit ${plan.beats_hit}/${plan.beats_in_video}` +
  (plan.hits_in_video ? `, drum hits hit ${plan.hits_hit}/${plan.hits_in_video}` : ''));
if (plan.beats_hit !== plan.beats_in_video) { console.error('beats not hit at frames ' + plan.beats_missed_frames.join(',')); process.exit(3); }
if (plan.hits_hit !== plan.hits_in_video) { console.error('drum hits not hit at frames ' + plan.hits_missed_frames.join(',')); process.exit(3); }
