# LOOKS EDIT ENGINE: System (v2)

Automated TikTok edit system for the looksism / looks niche. A customer fills in the order form
(`ui/`), and the system builds a finished, beat-locked 9:16 edit.

Run the website:

```bash
python3 ui/server.py
```

Then open http://localhost:8080. One order from the command line (the same pipeline the website runs):

```bash
python3 engine/make_edit.py --style "<what the customer typed>" --song song.mp3 --text "<exactly what the customer typed>" --notes "make it 10 seconds"
```

Needs: python3, node, ffmpeg, `pip install gallery-dl "opencv-python-headless<5" pillow fonttools rapidocr-onnxruntime`.
If installing rapidocr pulls in `opencv-python` 5.x, uninstall it and reinstall `opencv-python-headless<5`, because 5.x has no face cascades.

---

## 1. The order form (5 boxes)

| box | required | what the system does |
|---|---|---|
| **Requested edit** | yes | Who or what the edit is about, **whatever the customer types**: any person, look or vibe, or for Genetics any idea to tell a story about (“t1 smiles”, “its over for you”). The GIFs found on Pinterest for it make the edit; Genetics searches Pinterest per chapter of its story. Built-in categories: `pretty boy`, `chad`, `stacy`, `looksism` (= all three). |
| **Edit style** | yes | One of **Basic, Overlay, Genetics, Dissolve** (section 4a). Default Overlay. |
| **Song** | yes | The customer imports the file (mp3, wav, m4a, aac, ogg, flac, mp4, mov, webm; max 60 MB). The video is **exactly as long as the song**, with a **2 s audio fade-out**. Never looped or padded. |
| **Text on screen** + **Text style** | no | Shown **exactly as the customer typed it**, word for word (only wrapped to fit). Empty means no text. The system **never writes its own text**. Text style `Normal` is the only option for now. |
| **Additional notes** | no | Understood: video length (“make it 10 seconds”, “0:12”, “length 20”), “faster cuts”, “slower cuts”, “no overlay cards”, “lots of overlays” (also “hella overlays”, “overlays everywhere”), “shift with the music”, “no blur / hard cuts”, “full song”. Optional **inspiration edit** (video upload): we read its cut pace and overlays, never its clips. |

**Ask, don't guess.** When the system doesn't understand something, it asks the customer before doing any work,
e.g. *“I didn’t understand ‘make it vintage’ in your notes. Can you give an example for me? I can do things like…”*.
The same goes for an empty or unreadable edit style, contradictory notes (“faster but slower”), an impossible length,
a song file it can't read or find a beat in, and a style with no usable Pinterest GIFs (“Can you check the spelling,
or give an example for me of who you mean?”). See `engine/order.py`.

## 2. Clips: gathered on the spot, never stored

For every order, `engine/fetch_pinterest.py` searches Pinterest **right then** for what the customer typed
(several queries in parallel), downloads the GIF pins into that order's own folder `work/<order>/`, vets them,
renders, and **deletes the folder**. No clip library, and nothing is reused between orders. The uploaded song is deleted too.

* **Person** (any name the customer types): any GIF the **Pinterest search for that name** returns can be used;
  the pin text does not have to name them. People are never identified from their faces.
* **Category** (`pretty boy`, `chad`, `stacy`): pin text describes the picture rather than naming the category,
  so selection is the Pinterest search itself plus the vetting below.
* **Blocked pin text, every request:** shirtless, bikini, lingerie, underwear, nude, sexy, kiss, couple, cartoon, anime,
  webtoon, meme, gigachad, roblox, game, kid/child/baby/teen, sunglasses/glasses/shades, and similar.
* **Automatic vetting of every GIF:** it must move (not a still), not be choppy, show a clear face in at least 60% of the GIF,
  have **one clear main person** (other people may be in the shot as long as the
  requested person is there and is the main face; only a shot of two equal-size faces is rejected), be a close-up or medium close-up (face at least 25% of the frame),
  have **no burned-in text, caption or watermark** (OCR on 3 frames), have a clean window without internal cuts,
  and not be a duplicate of another clip in the same order.

## 3. Format

1080×1920 at 30 fps. Every clip is hard-cropped **1:1 centred on the face** (face about 40% of the square, eyes slightly above centre),
given the glam grade, scaled to 1080×1080 and placed at y = 420. Black bars sit above and below.

## 4a. The edit styles: what each does and when it is right

Every style cuts on the **main beats** of the customer's song (section 5), and **every effect is decided by that
song**, never copied from an inspiration edit's song. Every style also hears the song's **drops** (the bass coming
back after an intro, break or build, `detectDrops`): a drop is always a hard cut to a new clip, and the bass-less
stretch right before it is held on one clip (Basic, Dissolve) or carries the card set (Overlay).

| style | what it does | right for |
|---|---|---|
| **Basic** | Just clips: full-frame face shots, a cut on every main beat with a real hit, one clip held through the bass-less stretch before a drop, a hard cut on the drop. Soft one-frame ghost on normal cuts, no cards, no other effects. | Any song; when the clips should speak for themselves. |
| **Overlay** | Tilted photo cards that stack over the person's face in **card sets**, like the gio edit (customer rules 2026-12-18): a set goes **right BEFORE a big drop, never on it** (the intro, a break, a build: where the bass is gone). One base clip is held through that stretch; 2-3 cards ghost in on real hits (one soft frame, sharp ON the hit), stack with alternating tilts, then (when the song gives the hits) peel back off in reverse and the last one fades so the base is alone again; the frame before the drop is smeared and the drop itself is a **hard cut to a new clip**. No card is ever visible on or after the drop frame. At most **2 sets**, at most **3 cards** a set, biggest drops first; one clear drop = one set. A song with no drop gets ONE set in its clear intro (ending on the first big section start or bass entry), or none. Never at fixed places. Outside the sets: a cut on every main beat with a soft ghosted defocus (no dissolves, no streaks, no shake). | Any song with an intro, break or drop; the song decides where. |
| **Genetics** | Story edit, **written for each order** from the requested edit (`engine/story.py`): whatever the customer types (“t1 smiles”, “its over for you”, a person) becomes a story with a hook, a middle that builds and an ending. Claude writes it when `ANTHROPIC_API_KEY` is set (model `claude-opus-5-5`); without a key, or if that fails, the template library writes it, so an order never fails. Each chapter has its own caption, its own Pinterest search and a close-up on what the story is about (eyes, mouth, jaw, face). Chapters on the bars: **hook** (dissolves, flash on big hits), **rating ladder** (slanted slide-ins, one item per beat), **close-ups** (push-in zoom, flash into the chapter), **cards** (fast songs / lots of overlays only), **two panels on white** (the request vs a respectful contrast: smiling vs straight face, never a “bad” face), **outro**. A short song keeps the most important chapters (hook and outro always). If the customer types lines, those are the captions exactly as typed (“a > b > c” = ladder, “x vs y” = panels) and the story only picks the clips. Generated captions never insult or mock anyone and never use banned words. | Any idea, feature or person told as a story: “t1 smiles”, “hunter eyes”, “its over for you”, “the genetic lottery”. |
| **Dissolve** | Every clip melts into the next (double exposure) on the song's main beats (shots at least 0.5 s), one clip held through the bass-less stretch before a drop, a hard cut on the drop (never a dissolve into it), slow push-in on the last clip. The picture never fades: no fade from black, no dark dips. | Slow, moody, emotional songs. |

Notes still apply to every style: “faster / slower cuts” change the pace, “no overlay cards” removes cards,
“no blur / hard cuts” turns every transition into a hard cut, “lots of overlays” adds cards where the song hits.
An **inspiration edit** can set the pace and turn cards off; it never copies clips, text or the inspiration's song.

**Never used anywhere** (user rule 2026-12-14): Elliot Rodger or anything about him, and slurs. Checked in the
requested edit, the text and the notes (the customer is asked to change it) and in every Pinterest pin's text.
Inspiration edits are read for their style only; their captions are never reused.

## 4. Edit style (Overlay, the default; the gio edit is the customer's favourite)

* **Before a drop (or in a no-drop song's clear intro):** one base clip held to the drop. Cards: still photos, square,
  0.62-0.66 of the square wide, tilts alternating ±2-5°, ∓10-14°, ±13-17°, centred over the face. PEEL mode (enough
  hits): the cards come in during the first ~45% of the stretch, the top cards peel back off on later hits, card 1 fades
  over 6-10 frames, the base is alone >= 0.2 s (with just one clean hit to peel on: 2 cards, 1 peel); HOLD mode: every
  card is in by 60% of the stretch and the stack stays to the frame before the drop. A set never starts within 1 s of
  an earlier drop. That frame is smeared, the drop frame is a hard cut to a new clip. In every style, every clear drop
  gets one held clip through its bass-less stretch (it starts on a real hit where the stretch starts).
* **Body:** a cut on every main beat with a real hit (section 5): one steady pulse, about 1.1-2.1 cuts/s depending on the tempo.
* **Ghost-in (gio edit):** every new clip comes in soft and ghosted on its hit frame, sharp right after; cards ghost in
  one frame before their hit. No directional streaks, no shake, no zoom punches. The picture never fades; only the
  song fades out over its last 2 s.

Edit types the notes can switch to: `rapid` (“faster cuts”), `slow-burn` (“slower cuts”: one clip per beat),
`montage` (“no overlay cards”). `versus` alternates male and female categories. A single named person uses the `muse` type,
which is the overlay style with one person only.

**Where the overlay goes (customer, confirmed 2026-12-18):** "the overlay comes right before the drop, before the big
drops normally; it never goes on the drop." The engine finds the drops (`detectDrops`: the 30-150 Hz bass returns
>= 15 dB after a stretch without it; the drop time is the hit where the bass actually jumps) and plans the sets
(`planCardSets`, SPEC A3/A4). Everything else gets normal cuts on the main beats. “No overlay cards” turns them off;
“lots of overlays” keeps the same placement rules. An inspiration edit can set the cut pace and can turn cards off.
Notes always win.
**Overlay cards are photos (rule, user 2026-12-18):** every card uses a still Pinterest photo of the requested
person/category (searched on the spot with the GIFs, `fetch_pinterest.py --images`), never a GIF, unless no usable
photo is left. Photos are vetted like GIFs (clear face found by two detectors, one clear main person (others may be in it), close/medium shot, no text
or watermark, no collage, no duplicate re-posts with stickers/filters) and cropped square on the face, full resolution.

## 5. Beat lock (every type, every song)

* Beats: a spectral-flux onset envelope at about 5.8 ms resolution, a constant-tempo grid fitted by grid search plus least-squares refinement,
  each beat snapped to its real transient (±30 ms), bar downbeats, and off-beat hit flags.
* Cut frame = `round((beat_time − audio_start) × fps)`, computed from absolute times so there is no drift. Worst error is under half a frame (16.7 ms).
* **Cuts on the main beats, only on real hits (customer rules 2026-12-15 / 2026-12-18, every style but Genetics):**
  the engine finds the song's real hits the way a person hears them (`detectHits`: loudness-weighted spectral flux
  below 3 kHz, so kicks, 808s, snares and claps count and hi-hat/shaker ticks don't), plus bass onsets a drop starts
  on. It then cuts like a skilled editor (`selectCuts`, dynamic programming over those hits), the way the reference
  editors cut (d50: one cut on every main beat, a steady pulse locked to the kick/snare backbone):
  - **The pulse** = the song's own beat (tempo + phase measured from the song, never forced), folded into 0.40-0.95 s
    per beat (a 160 BPM reading counts 80; a slow 80 BPM song is cut on its beat, NOT on half beats). If the song's
    strong hits sit between the measured grid lines, the pulse is the grid shifted by half a beat.
  - **One cut per pulse beat that has a real hit** (target shot one beat; 2 beats where a beat has no real hit - nothing
    is invented); shots >= 0.30 s.
  - **Off-beat hits:** the steadier the song (how strongly its hits sit on the pulse), the more an off-beat hit costs.
    On a steady song a loud off-beat accent between two beats is skipped (d50's intro accents); on a loose/syncopated
    song the strongest hits still decide; a hit in a gap where the pulse beats on both sides are empty is free to be cut.
  - Strong hits and hits with a snare/clap crack win; a hit with a clearly stronger one within 0.2 s (a ghost, flam or
    in-between tick) is never a cut; every drop is a forced hard cut.
  "Hit all the good beats, not too many, not too fast or slow": ~1.2/s at 80 BPM, ~1.5/s at 90, up to ~2/s at 120+
  (the old half-beat target cut d50 at 1.9/s with 37 % of the cuts off the pulse). No cut ever lands on an empty grid
  beat. Genetics keeps its own rules (a cut or card on every hit).
* **Tempo:** found by the engine (it sets the pulse the cuts follow, but every cut is still on a real hit, never on the grid itself); a customer can still give it in the notes (“120 bpm”). Never guess a tempo override for a customer song.
* **End:** only the song fades out (last 2 s); the picture never fades.
  A beat always wins over a half or quarter cut. The shortest clip is 4 frames.
* Slots tile the timeline with no gaps and no free frames.

## 6. Render QA (every order)

1. Output frame count = plan `total_frames`.
2. Beats hit = beats in the video.
3. No off-beat hard cut: any new picture that does not land on a planned beat frame is flagged.

Every clip is analysed for internal cuts, and a window without one is chosen.

## 7. Files

| file | role |
|---|---|
| `ui/index.html`, `ui/server.py` | Order website: white with red accents, live text preview in the TikTok font, progress, download, questions to the customer |
| `engine/make_edit.py` | One order: read the order → plan → gather clips → render → clean up |
| `engine/order.py` | Understands the notes and edit style, and writes the questions back to the customer |
| `engine/engine.js`, `engine/plan.js` | Beat analysis + cut plan |
| `engine/fetch_pinterest.py` | On-the-spot Pinterest gathering + automatic vetting |
| `engine/render.py` | Face crop, cards, blur, text (`TEXT_STYLES`), encode, QA |
| `fonts/TikTokSans-*.ttf` | TikTok Sans (the `normal` text style uses SemiBold 600, 58 px on 1080, tracking −2, 3 px black outline) |
| `archive/` | Old clips from earlier versions, not used by the system |
