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

## 1. The order form (4 boxes)

| box | required | what the system does |
|---|---|---|
| **Edit style** | yes | Who or what the edit is about, **Whatever the customer types**: any person, look or vibe. The GIFs found on Pinterest for it make the edit. Built-in categories: `pretty boy`, `chad`, `stacy`, `looksism` (= all three). |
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
  show one dominant person (not two or more), be a close-up or medium close-up (face at least 25% of the frame),
  have **no burned-in text, caption or watermark** (OCR on 3 frames), have a clean window without internal cuts,
  and not be a duplicate of another clip in the same order.

## 3. Format

1080×1920 at 30 fps. Every clip is hard-cropped **1:1 centred on the face** (face about 40% of the square, eyes slightly above centre),
given the glam grade, scaled to 1080×1080 and placed at y = 420. Black bars sit above and below.

## 4. Edit style (reference #1, “overlay”, the default)

* **Intro (about 2 s):** a base clip, with tilted face **cards** (66–74% of the square wide, tilted 4–13° alternately)
  stacked on it every half beat (every quarter beat on slow songs), the earlier cards still showing underneath.
  Then the base appears alone for the last beat, and the body starts on a downbeat.
* **Body:** a new clip on **every beat** (every half beat when the beat is longer than 0.56 s), plus extra half-beat cuts on real off-beat hits,
  and a faster stutter on the 2 beats before every phrase downbeat. Clips last about 0.3–0.5 s.
* **Mid-song card moment:** around 55% of the song, cards land on the half beats over a full-frame clip.
* **Whip-in:** the first frame of every new clip or card is motion-blurred. A 0.4 s fade to black ends the video.

Edit types the notes can switch to: `rapid` (“faster cuts”), `slow-burn` (“slower cuts”: one clip per beat),
`montage` (“no overlay cards”). `versus` alternates male and female categories. A single named person uses the `muse` type,
which is the overlay style with one person only.

**Overlay cards only on upbeat, high-tempo songs:** the card-stack intro and the mid-song card moment are used only when
the song is at least **115 BPM**. Below that every edit type uses full-frame clips only (no cards); every beat is still cut.
Exceptions: when the customer's notes ask for “lots of overlays”, cards stack in on every bar, at any tempo (the customer
asked); “no overlay cards” turns them off. An inspiration edit can set the cut pace (faster/slower than our normal pace)
and can turn cards off when it has none, but never forces cards onto a slow song. Notes always win over the inspiration.

## 5. Beat lock (every type, every song)

* Beats: a spectral-flux onset envelope at about 5.8 ms resolution, a constant-tempo grid fitted by grid search plus least-squares refinement,
  each beat snapped to its real transient (±30 ms), bar downbeats, and off-beat hit flags.
* Cut frame = `round((beat_time − audio_start) × fps)`, computed from absolute times so there is no drift. Worst error is under half a frame (16.7 ms).
* **Every beat in the video is hit:** each beat has a cut, a card or the intro change on its frame. `plan.js` refuses a plan that misses one.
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
