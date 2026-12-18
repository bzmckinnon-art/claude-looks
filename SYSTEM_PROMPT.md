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
| **Edit style** | yes | One of **Basic, Overlay, Genetics, Dissolve, Split** (section 4a). Default Overlay. |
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

## 4a. The five edit styles: what each does and when it is right

Every style cuts on every beat of the customer's song, and **every effect is decided by that song**, never copied
from an inspiration edit's song: the engine measures each beat's hit strength relative to the song's own median beat
(`hitAt`) and picks the effect from it. Big hit (>= 1.8x) / accent (>= 1.35x, 1.2x with lots of overlays) /
hit (>= 0.8x, 0.7x) / soft (< 0.6-0.7x).

| style | what it does | right for |
|---|---|---|
| **Basic** | Just clips: full-frame face shots, hard cuts on every beat (plus half-beat cuts where the song hits). No cards, no effects. | Any song; when the clips should speak for themselves. |
| **Overlay** | Tilted photo cards that stack over the person's face in **card sets** (rules, user 2026-12-18): at most **2 sets** in a video, at most **3 cards** a set, and a whole set lasts **one clip of one beat**: the clip starts on one of the song's best hits, 2-3 cards stack in fast on the hits inside that beat, and the cards clear with the next cut. Sets are placed by the song only (its strongest moments, scored from its hits; never fixed at the start / middle / end); a song with one strong moment gets one set. Transitions like the gio edit: a soft ghosted defocus into each new clip and card (no streaks, no shake); soft beats melt in. Card position and size vary but always cover the face. | Any song, any tempo: picking Overlay always gives at least one card set, on the song's best moment. |
| **Genetics** | Story edit, **written for each order** from the requested edit (`engine/story.py`): whatever the customer types (“t1 smiles”, “its over for you”, a person) becomes a story with a hook, a middle that builds and an ending. Claude writes it when `ANTHROPIC_API_KEY` is set (model `claude-opus-5-5`); without a key, or if that fails, the template library writes it, so an order never fails. Each chapter has its own caption, its own Pinterest search and a close-up on what the story is about (eyes, mouth, jaw, face). Chapters on the bars: **hook** (dissolves, flash on big hits), **rating ladder** (slanted slide-ins, one item per beat), **close-ups** (push-in zoom, flash into the chapter), **cards** (fast songs / lots of overlays only), **two panels on white** (the request vs a respectful contrast: smiling vs straight face, never a “bad” face), **outro**. A short song keeps the most important chapters (hook and outro always). If the customer types lines, those are the captions exactly as typed (“a > b > c” = ladder, “x vs y” = panels) and the story only picks the clips. Generated captions never insult or mock anyone and never use banned words. | Any idea, feature or person told as a story: “t1 smiles”, “hunter eyes”, “its over for you”, “the genetic lottery”. |
| **Dissolve** | Every clip melts into the next (double exposure), fade-in from black, **dark dip** on every second downbeat that the song accents, slow push-in on the last clip. | Slow, moody, emotional songs. |
| **Split** | Matched to the Split inspiration edit: a **new GIF on every beat** (never jump cuts, punch-ins or zooms). **Start: a slow zoom-in from a small box** that lands full size exactly on a beat (the first beat at least 0.5 s in), then holds to the next beat. **At most 3 hard split screens, only on the song's biggest beats** (the strongest hits, well above the song's usual beat, at least a bar apart): the new clip snaps into one half on the beat, the whole frame a third of a beat later (left, right, top). **No flashes.** Every other beat a hard cut. | One person, any song with a clear beat. |

Notes still apply to every style: “faster / slower cuts” change the pace, “no overlay cards” removes cards,
“no blur / hard cuts” turns every transition into a hard cut, “lots of overlays” adds cards where the song hits.
An **inspiration edit** can set the pace and turn cards off; it never copies clips, text or the inspiration's song.

**Never used anywhere** (user rule 2026-12-14): Elliot Rodger or anything about him, and slurs. Checked in the
requested edit, the text and the notes (the customer is asked to change it) and in every Pinterest pin's text.
Inspiration edits are read for their style only; their captions are never reused.

## 4. Edit style (reference #1, “overlay”, the default)

* **Intro (about 2 s):** a base clip, with tilted face **cards** (66–74% of the square wide, tilted 4–13° alternately)
  stacked on it every half beat (every quarter beat on slow songs), the earlier cards still showing underneath.
  Then the base appears alone for the last beat, and the body starts on a downbeat.
* **Body:** a new clip on **every beat** (every half beat when the beat is longer than 0.56 s), plus extra half-beat cuts on real off-beat hits,
  and a faster stutter on the 2 beats before every phrase downbeat. Clips last about 0.3–0.5 s.
* **Mid-song card moment:** around 55% of the song, cards land on the half beats over a full-frame clip.
* **Ghost-in (gio edit):** every new clip or card comes in soft and ghosted for 1-2 frames, then sharp; no directional streaks or shake. The picture never fades; only the song fades out over its last 2 s.

Edit types the notes can switch to: `rapid` (“faster cuts”), `slow-burn` (“slower cuts”: one clip per beat),
`montage` (“no overlay cards”). `versus` alternates male and female categories. A single named person uses the `muse` type,
which is the overlay style with one person only.

**Overlay cards come with the Overlay style, on any song:** when the customer picks Overlay there is always at least
one card set, whatever the tempo. The song decides WHERE and HOW MANY: at most 2 sets of at most 3 cards, each set one
beat long, on the song's strongest moments (stricter tiers first: best hit + good hits within one beat; looser only
when a song has no such moment). Everything else gets normal cuts on the real hits. “No overlay cards” turns them
off. An inspiration edit can set the cut pace and can turn cards off when it has none. Notes always win.
**Overlay cards are photos (rule, user 2026-12-18):** every card uses a still Pinterest photo of the requested
person/category (searched on the spot with the GIFs, `fetch_pinterest.py --images`), never a GIF, unless no usable
photo is left. Photos are vetted like GIFs (clear face found by two detectors, one clear main person (others may be in it), close/medium shot, no text
or watermark, no collage, no duplicate re-posts with stickers/filters) and cropped square on the face, full resolution.

## 5. Beat lock (every type, every song)

* Beats: a spectral-flux onset envelope at about 5.8 ms resolution, a constant-tempo grid fitted by grid search plus least-squares refinement,
  each beat snapped to its real transient (±30 ms), bar downbeats, and off-beat hit flags.
* Cut frame = `round((beat_time − audio_start) × fps)`, computed from absolute times so there is no drift. Worst error is under half a frame (16.7 ms).
* **Every real beat in the video is hit:** each hit the song has gets a cut, a card or the intro change on its frame, and nothing else does. `plan.js` refuses a plan that misses one.
* **Every real beat is hit, and nothing else (rule for every song a customer uploads, every style; 2026-12-15,
  tightened 2026-12-18 after "you hit beats you made up"):** the engine finds the song's real hits the way a person
  hears them (`detectHits`: loudness-weighted spectral flux below 3 kHz, so kicks, 808s, snares and claps count and
  hi-hat/shaker ticks don't; each hit must stand out of the sound around it; quiet stretches use their softer hits).
  EVERY one of those hits, weak ones included, gets a cut or a card on its exact frame, and NO cut or card goes
  anywhere else: a tempo-grid beat with no hit on it gets no cut. Hits closer than the shortest clip (4 frames, a
  flam) count as one. Stack bases, stack ends and cards are all on real hits. `plan.js` refuses a plan that misses a
  hit. Checked against where human editors cut in the user's inspo TikToks.
* **Tempo:** found by the engine (only used to group hits; cuts follow the real hits, never the grid); a customer can still give it in the notes (“120 bpm”). Never guess a tempo override for a customer song.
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
