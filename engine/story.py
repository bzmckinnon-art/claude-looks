#!/usr/bin/env python3
"""Genetics (story) edit: write a story for whatever the customer typed as the requested edit.

    python3 engine/story.py --request "t1 smiles" [--text "<lines the customer typed>"] [--seed 7]

Prints one JSON object:
    {"request", "title", "gender", "source": "claude" | "template",
     "chapters": [{"device", "line", "items"?, "pair"?, "focus"?, "query", "query2"?, "prio"}],
     "fallback": {query: backup query}}

A chapter is one part of the story and runs from one downbeat to another (engine.js storyChapters):
    hook    the opening line over full face shots
    eyes    a close-up chapter; "focus" picks what the close-up is on: eyes | mouth | jaw | face
    ladder  a rating ladder, one item per beat ("Closed smile > Half smile > Full smile")
    cards   photo cards stacked over the face (only on songs with overlay cards)
    panels  two panels, top and bottom, one caption each: the request and a respectful contrast
    outro   the last line
"prio" says what to drop first when the song is short (higher = dropped first). "query" is the Pinterest
search for that chapter's clips; "query2" the bottom panel's. "fallback" maps a query to a wider search used
when Pinterest has too few GIFs for it.

The story is new for every order: with an Anthropic API key (ANTHROPIC_API_KEY) Claude writes it for the
request; without one (or if that fails) it is built from the template library below, picked with the order's
seed. Lines the customer typed always win: then only the searches and close-ups come from here.

Comparisons stay respectful: a smile next to a straight face, never a "bad" face, a real person mocked,
an insult or a slur. Nothing about Elliot Rodger, ever (order.BANNED).
"""
import argparse
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import order as O  # noqa: E402

DEVICES = ('hook', 'eyes', 'ladder', 'cards', 'panels', 'outro')
FOCUS = ('eyes', 'mouth', 'jaw', 'face')
QUERY_RE = re.compile(r"^[a-z0-9 .'&-]{2,60}$")
# words a generated line may never use: no mocking, no insults (the customer's own lines are checked by order.py)
NASTY = re.compile(r"\b(ugly|uglies|subhuman|incel\w*|cope|coping|rotting|trash|disgusting|hideous|gross|loser\w*|freak\w*|"
                   r"retard\w*|fatty|manlet|deformed|mutant|rope|kys|suicide|kill\w*)\b", re.I)
FEMALE = re.compile(r"\b(women|woman|girls?|female|her|she|stac(?:y|ies|ys)|becky|ladies|lady|queen|model girls?)\b", re.I)
MALE = re.compile(r"\b(men|man|guys?|boys?|male|chads?|his|he|king|pretty boys?)\b", re.I)


def title_case(req):
    """'t1 smiles' -> 'T1 smiles', 'taylor hill' -> 'Taylor Hill' (names), keeps ratings like T1/HTN upper case."""
    words = req.strip().split()
    out = []
    for w in words:
        if re.fullmatch(r"(t\d|[a-z]?\d+/\d+|nt|ltn|mtn|htn|psl|dna)", w, re.I):
            out.append(w.upper() if not '/' in w else w)
        else:
            out.append(w)
    s = ' '.join(out)
    if not O.is_topic(req) and not PACK_RE.search(req):   # a person or a thing: every word capitalised
        return ' '.join(w if w.isupper() or re.search(r'\d', w) else w.capitalize() for w in s.split())
    return s[0].upper() + s[1:] if s else s


# ---------------------------------------------------------------- template library
# {T} = the request as typed (title-cased), {g} = man / woman, {G} = male / female.
PACKS = [
    dict(name='smile', re=r"smil|teeth|grin|laugh|dimple", focus='mouth',
         hero=['{g} smiling aesthetic', '{G} model smile'], contrast='{g} serious face aesthetic',
         hooks=['{T}.', 'The power of {T}', 'All about {T}', 'The truth about {T}'],
         facts=['A real smile reaches the eyes', 'A smile reads as warm and trustworthy', 'Straight, bright, symmetrical',
                'People remember how you made them feel', 'Confidence you can see', 'It lights up the whole face'],
         ladder=[['Closed smile', 'Half smile', 'Full smile', '{t}'], ['Smirk', 'Grin', 'Laugh', '{t}']],
         pairs=[['Smiling', 'Straight face'], ['{t}', 'No smile'], ['With a smile', 'Without']],
         cards=['Every angle', 'Candid > posed', 'Natural'],
         outros=['Smile more.', 'It costs nothing.', 'Genetics did the rest.', 'Never stop smiling.']),
    dict(name='jaw', re=r"jaw|chin|mandible|gonial|bone ?structure|chisel", focus='jaw',
         hero=['{g} jawline aesthetic', '{G} model side profile'], contrast='{g} soft face aesthetic',
         hooks=['{T}.', 'Let’s talk about {T}', 'The power of {T}'],
         facts=['Bone structure frames everything', 'Sharp angles catch the light', 'Forward growth starts young',
                'Strong chin, clean lines', 'It holds up from every angle'],
         ladder=[['Soft', 'Defined', 'Sharp', 'Chiseled'], ['5/10', '7/10', '9/10', '{t}']],
         pairs=[['Defined jaw', 'Soft jaw'], ['Side profile', 'Front profile']],
         cards=['Every angle', 'No bad angles'],
         outros=['Bone structure is forever.', 'Genetics.', 'Built different.']),
    dict(name='eyes', re=r"eyes?\b|canthal|hunter|lash|brows?\b|gaze|stare", focus='eyes',
         hero=['{g} hunter eyes aesthetic', '{G} model eyes'], contrast='{g} soft eyes aesthetic',
         hooks=['{T}.', 'The eyes say everything', 'All about {T}'],
         facts=['Positive canthal tilt', 'Low-set brows, deep-set eyes', 'One look says everything',
                'The first thing people notice', 'Intensity you can’t fake'],
         ladder=[['Soft eyes', 'Neutral', 'Hunter eyes'], ['Look', 'Stare', 'Gaze', '{t}']],
         pairs=[['Hunter eyes', 'Soft eyes'], ['Intense', 'Gentle']],
         cards=['That stare', 'Every angle'],
         outros=['The eyes never lie.', 'Genetics.', 'Can’t teach that.']),
    dict(name='glowup', re=r"glow ?up|transformation|before and after|level ?up|looksmax\w*", focus='face',
         hero=['{g} glow up aesthetic', '{G} model aesthetic'], contrast='{g} natural face aesthetic',
         hooks=['{T}.', 'All about {T}', 'The truth about {T}'],
         facts=['Sleep, skin, haircut, posture', 'Small habits, big change', 'Consistency beats everything',
                'Confidence is the last step'],
         ladder=[['Day 1', 'Day 30', 'Day 90', 'Day 365']],
         pairs=[['After', 'Before'], ['Now', 'Then']],
         cards=['Every angle', 'New era'],
         outros=['Start today.', 'Your turn.', 'Glow up season.']),
    dict(name='skin', re=r"skin|acne|complexion|glass skin", focus='face',
         hero=['{g} clear skin aesthetic', '{G} model glowing skin'], contrast='{g} natural face aesthetic',
         hooks=['{T}.', 'All about {T}', 'The truth about {T}'],
         facts=['Clear skin reads as healthy', 'Sleep, water, sunscreen', 'Even tone, soft light',
                'Healthy skin is the best filter', 'Consistency shows'],
         ladder=[['Dull', 'Clear', 'Glowing', 'Glass skin']],
         pairs=[['Glowing', 'Tired'], ['Hydrated', 'Dry']],
         cards=['No filter', 'Every light'],
         outros=['Take care of your skin.', 'Glow is a habit.', 'Genetics + routine.']),
    dict(name='hair', re=r"hair|curls?|fringe|hairline|mullet|flow", focus='face',
         hero=['{g} hair flip aesthetic', '{G} model hair'], contrast='{g} messy hair aesthetic',
         hooks=['{T}.', 'Never underestimate {T}', 'All about {T}'],
         facts=['Hair frames the face', 'Thick, healthy, effortless', 'The right cut changes everything',
                'Movement catches the eye'],
         ladder=[['Buzz', 'Short', 'Flow', '{t}']],
         pairs=[['Good hair day', 'Bad hair day'], ['Styled', 'Just woke up']],
         cards=['Every angle', 'Hair flip'],
         outros=['Hair is half the face.', 'Genetics.', 'Find your cut.']),
    dict(name='height', re=r"height|tall|6'|6ft|six foot|six five", focus='face',
         hero=['tall {g} aesthetic', '{G} model walking'], contrast='{g} casual aesthetic',
         hooks=['{T}.', 'All about {T}', 'The power of {T}'],
         facts=['Presence before a word is said', 'Posture is half of it', 'Seen from across the room'],
         ladder=[["5'9", "6'0", "6'2", "6'4"]],
         pairs=[['Standing tall', 'Slouching']],
         cards=['Presence', 'Every angle'],
         outros=['Stand up straight.', 'Genetics.', 'Presence is everything.']),
    dict(name='profile', re=r"nose|profile|side profile|cheek|cheekbones|lips?\b|maxilla|zygo", focus='face',
         hero=['{G} model side profile', '{g} cheekbones aesthetic'], contrast='{g} front face aesthetic',
         hooks=['{T}.', 'The art of {T}', 'All about {T}'],
         facts=['High cheekbones catch the light', 'Balance is everything', 'A profile you can’t forget',
                'Harmony beats any single feature'],
         ladder=[['Balanced', 'Striking', 'Sculpted', '{t}']],
         pairs=[['Side profile', 'Front profile'], ['Light', 'Shadow']],
         cards=['Every angle', 'No bad angles'],
         outros=['Harmony.', 'Genetics.', 'Built different.']),
    dict(name='genetics', re=r"genetic|genes?\b|dna|lottery|looksism|lookism|psl|blackpill|halo|mog\w*|pretty privilege|"
                             r"attractive\w*|beauty|chad|stacy|pretty boy", focus='eyes',
         hero=None, contrast=None,
         hooks=['{T}.', 'Let’s talk about {T}', 'The truth about {T}', '{T}: a breakdown'],
         facts=['You don’t choose your face', 'Pretty privilege is real', 'The halo effect: looks = trust',
                'Symmetry, ratios, harmony', 'Some people are just born with it', 'First impressions in 0.1 seconds'],
         ladder=[['5/10', '6/10', '7/10', '8/10', '9/10', '10/10'], ['LTN', 'MTN', 'HTN', 'Chadlite', 'Chad']],
         pairs=[['Born with it', 'Built over time'], ['Genetics', 'Effort']],
         cards=['Every angle', 'No bad angles', 'Main character'],
         outros=['It’s genetic.', 'Born, not made.', 'The lottery is real.', 'Genetics.']),
]
PACK_RE = re.compile('|'.join(p['re'] for p in PACKS), re.I)

GENERIC = dict(
    name='generic', focus='eyes',
    hooks=['{T}.', 'Let’s talk about {T}', 'This is {T}', '{T}: a breakdown', 'All about {T}'],
    facts=['Some things can’t be taught', 'Born with it', 'No bad angles', 'The details matter', 'Effortless',
           'Main character energy', 'Every frame a photo', 'Presence you can feel'],
    ladder=[['Good', 'Great', 'Elite', '{t}'], ['7/10', '8/10', '9/10', '{t}'], ['Rare', 'Rarer', '{t}']],
    pairs=[['Candid', 'Posed'], ['Natural', 'Effortless'], ['Every angle', 'Every light']],
    cards=['Every angle', 'No bad angles', 'Main character'],
    outros=['{T}. Enough said.', 'Built different.', 'Genetics.', 'Simply {T}.', 'Unmatched.'],
)


COMMON = r"(you|your|yours|for|its|it's|it’s|the|my|me|i|is|are|was|when|how|why|what|over|no|not|never|all|every|" \
         r"just|to|of|in|on|and|or|this|that|be|being|life|day|days|money|old|new|gym|vibes?|era|energy|mode)"


def name_like(s):
    """'taylor hill' yes; 'its over for you', 'old money aesthetic' no."""
    w = s.lower().split()
    return 1 <= len(w) <= 4 and all(re.fullmatch(r"[a-z][a-z.'-]*", x) for x in w) \
        and not any(re.fullmatch(COMMON, x) for x in w) and not re.search(r"aesthetic|core$", s.lower())


def find_pack(req):
    for p in PACKS:
        if re.search(p['re'], req, re.I):
            return p
    return None


def leftover(req, pack):
    """The words of the request that are not the feature / topic words: a person or subject ("taylor hill smile")."""
    filler = r"(t\d|tier|top|god|high|elite|perfect|good|best|great|nice|the|a|an|of|on|in|with|and|for|benefits?|why|how|" \
             r"edit|men|women|man|woman|guys?|girls?|boys?|male|female|looks?|s|'s|vs|aesthetic)"
    rest = re.sub(r"\b\w*(?:%s)\w*\b" % pack['re'], ' ', req, flags=re.I) if pack else req
    return [w for w in re.sub(r"[^a-z0-9 .'&-]", ' ', rest.lower()).split() if not re.fullmatch(filler, w)]


GENDER_WORDS = r"(men|women|man|woman|guys?|girls?|boys?|male|female|ladies|lady)"


def feature(T):
    """'Jawline women' -> 'Jawline' (the ladder's top rung and short labels)."""
    w = [x for x in T.split() if not re.fullmatch(GENDER_WORDS, x, re.I)]
    s = ' '.join(w)
    return s[:1].upper() + s[1:] if s else ''


def gender_of(req):
    f, m = bool(FEMALE.search(req)), bool(MALE.search(req))
    return 'f' if f and not m else 'm' if m and not f else None


def template_story(req, seed):
    rnd = random.Random(f'{req}|{seed}')
    pack = find_pack(req)
    rest = leftover(req, pack) if pack else None
    if rest and not (len(rest) >= 2 and name_like(' '.join(rest))):
        rest = None   # one stray word ("gym glow up") is not a person to search for
    T = title_case(req)
    if rest:   # capitalise the subject's name inside "taylor hill smile"
        T = ' '.join(w.capitalize() if w.lower() in rest and not re.search(r'\d', w) else w for w in T.split())
    t = feature(T)
    if not t or len(t) > 16:   # ladder items stay short
        t = '10/10' if rnd.random() < 0.5 else 'Elite'
    gender = gender_of(req)
    g = gender or 'm'
    fill = lambda s: s.replace('{T}', T).replace('{t}', t).replace('{g}', 'woman' if g == 'f' else 'man') \
        .replace('{G}', 'female' if g == 'f' else 'male')
    if pack is None and name_like(req):
        lib, hero, contrast = GENERIC, [req.lower()], None
    elif pack is None:
        # a phrase or a mood ("its over for you"): the words are the caption, the clips are the looksism faces
        lib = dict(GENERIC, hooks=['{T}.', '{T}?', '“{T}”'], outros=['Built different.', 'Genetics.', 'Unmatched.', '{T}.'],
                   ladder=[['Good', 'Great', 'Elite', '10/10'], ['7/10', '8/10', '9/10', '10/10']])
        hero = ['stacy'] if gender == 'f' else ['pretty boy', 'chad']
        contrast = None
    elif pack['name'] == 'genetics':
        lib, contrast = pack, None
        hero = ['stacy'] if gender == 'f' else ['pretty boy', 'chad'] if gender == 'm' else ['pretty boy', 'chad', 'stacy']
    else:
        lib = pack
        hero = [fill(q) for q in pack['hero']]
        contrast = fill(pack['contrast'])
    if rest:
        # a subject named in the request ("taylor hill smile"): only their GIFs, and the panels compare two of their
        # own moments (no stranger is put next to them)
        hero, contrast = [' '.join(rest)], None
        lib = dict(lib, pairs=GENERIC['pairs'])
    fb_q = 'stacy' if g == 'f' else 'pretty boy'
    pick = lambda xs: fill(rnd.choice(xs))
    used = set()

    def line(xs):
        c = [x for x in xs if fill(x) not in used] or xs
        s = pick(c)
        used.add(s)
        return s
    qi = [0]

    def hq():
        q = hero[qi[0] % len(hero)]
        qi[0] += 1
        return q
    pair = [fill(x) for x in rnd.choice(lib['pairs'])]
    pq = hq()
    panels_q2 = contrast or pq
    ch = [
        dict(device='hook', line=line(lib['hooks']), query=hq(), prio=0),
        dict(device='eyes', line=line(lib['facts']), focus=lib.get('focus', 'eyes'), query=hq(), prio=3),
        dict(device='ladder', line=None, items=[fill(x) for x in rnd.choice(lib['ladder'])], query=hq(), prio=4),
        dict(device='cards', line=line(lib['cards']), query=hq(), prio=6),
        dict(device='panels', line=None, pair=pair, query=pq, query2=panels_q2, prio=2),
        dict(device='hook', line=line(lib['facts']), query=hq(), prio=5),
        dict(device='outro', line=line(lib['outros']), query=hero[0], prio=1),
    ]
    # the middle can swap: ladder before or after the close-up, cards before or after the panels
    if rnd.random() < 0.5:
        ch[1], ch[2] = ch[2], ch[1]
    if rnd.random() < 0.5:
        ch[3], ch[4] = ch[4], ch[3]
    for c in ch:
        if c.get('items'):
            c['line'] = ' > '.join(c['items'])
        if c.get('pair'):
            c['line'] = ' vs '.join(c['pair'])
    queries = {c['query'] for c in ch} | {c['query2'] for c in ch if c.get('query2')}
    fallback = {q: fb_q for q in queries if q not in ('pretty boy', 'chad', 'stacy')}
    return dict(request=req, title=T, gender=gender, source='template', topic=lib['name'], chapters=ch, fallback=fallback)


# ---------------------------------------------------------------- Claude
SCHEMA = {
    'type': 'object',
    'properties': {
        'gender': {'type': 'string', 'enum': ['m', 'f', 'mixed']},
        'chapters': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {
                'device': {'type': 'string', 'enum': list(DEVICES)},
                'line': {'type': 'string'},
                'items': {'type': 'array', 'items': {'type': 'string'}},
                'pair': {'type': 'array', 'items': {'type': 'string'}},
                'focus': {'type': 'string', 'enum': list(FOCUS)},
                'query': {'type': 'string'},
                'query2': {'type': 'string'},
                'prio': {'type': 'integer'},
            },
            'required': ['device', 'line', 'items', 'pair', 'focus', 'query', 'query2', 'prio'],
            'additionalProperties': False}},
    },
    'required': ['gender', 'chapters'],
    'additionalProperties': False,
}

PROMPT = """You are the story writer for a TikTok "looks" edit: captions that appear on the beat over face clips found on Pinterest.
Every order is different. Read what the customer asked for and build the story THEY asked for: its subject, its angle
and its tone come from their words, not from a formula. A request can be a person ("taylor hill"), a feature
("t1 smiles"), a looksmax idea ("hunter eyes", "the genetic lottery"), a phrase or a mood ("its over for you",
"old money"), or anything else. Work out what a viewer of that edit would want to be told, and tell it as a story
with a beginning (hook), a middle that builds (facts, benefits, a rating ladder, a comparison) and an ending that lands.

Requested edit: "{req}"
{notes}
The song has room for about {bars} chapters (one chapter = one bar of music). Write {lo} to {hi} chapters.

Chapter devices:
- hook: one caption over full face shots. The first chapter is always a hook; you may use another hook later.
- eyes: a close-up chapter with one caption. "focus" is what the close-up shows: eyes, mouth (smiles, lips),
  jaw (jawline, chin) or face.
- ladder: 3 to 6 short "items" that climb one per beat, e.g. ["Closed smile","Half smile","Full smile","T1 smile"].
- cards: one caption while photo cards stack over the face.
- panels: two panels; "pair" = [top caption, bottom caption]: the request on top, a contrast below. The contrast is
  respectful: smiling vs straight face, styled vs just woke up, now vs then. Never a "bad" or ugly face.
- outro: the last chapter, the line that lands.
At most one ladder, one panels and one cards chapter.

"prio": what to drop first if the song turns out shorter: 0 for the hook, 1 the outro, then 2, 3, 4... for the rest
from most to least important to the story (every chapter a different number).

Rules:
- Captions at most 40 characters; ladder items and panel captions at most 16. No emoji, no hashtags.
- Tone follows the request (hype, calm, brutally honest), but never insult or mock anyone: no "ugly", no slurs, no
  "subhuman", no mocking a real person, nothing sexual, nothing about minors, nothing about self-harm or violence,
  never anything about Elliot Rodger. A request like "its over for you" is told as honest motivation, not as an insult.
- "query" is the Pinterest search for that chapter's clips: 2 to 5 lowercase words that find GIFs of ONE person's
  face close up ("man smiling aesthetic", "male model side profile", "woman hunter eyes aesthetic"). For a named
  person, their name. "query2" is the bottom panel's search; for every other chapter repeat "query". Letters, digits
  and spaces only. Keep to at most 4 different searches in the whole story.
- Fill every field: [] for items / pair and "" for line where a device has none, focus "face" where it does not apply.
- gender: who the clips show (m, f or mixed).
{text}"""


def claude_story(req, text, seed, bars=8, notes=''):
    if not os.environ.get('ANTHROPIC_API_KEY'):
        return None
    import anthropic
    client = anthropic.Anthropic(timeout=90.0, max_retries=2)
    extra = ''
    if text.strip():
        extra = ('\nThe customer typed their own captions. They are shown exactly as typed, in this order, one chapter '
                 'each (a line with " > " is a ladder, " vs " is panels). Write one chapter per line with that line '
                 'as its caption, and choose the devices, close-ups and searches that fit them:\n' + text.strip())
    bars = max(1, int(bars))
    hi = max(1, min(9, bars))
    lo = max(1, min(hi, 4 if bars >= 6 else bars))
    resp = client.beta.messages.create(
        model='claude-opus-5-5',
        max_tokens=8000,
        betas=['server-side-fallback-2026-07-01'],
        fallbacks='default',
        output_config={'effort': 'medium', 'format': {'type': 'json_schema', 'schema': SCHEMA}},
        messages=[{'role': 'user', 'content': PROMPT.format(
            req=req, bars=bars, lo=lo, hi=hi, text=extra,
            notes=f'Customer notes: "{notes.strip()}"\n' if notes.strip() else '') + f'\n(order {seed})'}],
    )
    if resp.stop_reason != 'end_turn':
        return None
    return from_claude(req, json.loads(next(b.text for b in resp.content if b.type == 'text')))


def from_claude(req, data):
    ch = []
    for i, c in enumerate(data['chapters']):
        d = {'device': c['device'], 'query': re.sub(r'\s+', ' ', c['query'].strip().lower()), 'prio': int(c.get('prio', i))}
        if c['device'] == 'ladder':
            d['items'] = [x.strip() for x in c['items'] if x.strip()][:6]
            d['line'] = ' > '.join(d['items'])
        elif c['device'] == 'panels':
            d['pair'] = [x.strip() for x in c['pair']][:2]
            d['line'] = ' vs '.join(d['pair'])
            d['query2'] = re.sub(r'\s+', ' ', (c['query2'] or c['query']).strip().lower())
        else:
            d['line'] = c['line'].strip()
        if c['device'] == 'eyes':
            d['focus'] = c['focus']
        ch.append(d)
    if ch:
        ch[0]['prio'] = 0
        last = [c for c in ch if c['device'] == 'outro']
        if last:
            last[-1]['prio'] = 1
    g = data['gender']
    fb_q = 'stacy' if g == 'f' else 'pretty boy'
    queries = {c['query'] for c in ch} | {c['query2'] for c in ch if c.get('query2')}
    return dict(request=req, title=title_case(req), gender=None if g == 'mixed' else g, source='claude',
                topic='claude', chapters=ch, fallback={q: fb_q for q in queries if q not in ('pretty boy', 'chad', 'stacy')})


def valid(story):
    """A story must be safe and usable before it reaches a video; anything off -> the template writes it instead."""
    ch = story.get('chapters') or []
    if not (3 <= len(ch) <= 9) or ch[0]['device'] != 'hook':
        return False
    for c in ch:
        if c['device'] not in DEVICES or not QUERY_RE.match(c['query']) or O.BANNED.search(c['query']):
            return False
        if c.get('query2') and not QUERY_RE.match(c['query2']):
            return False
        texts = [c.get('line') or ''] + list(c.get('items') or []) + list(c.get('pair') or [])
        for s in texts:
            if len(s) > 60 or O.BANNED.search(s) or NASTY.search(s) or re.search(r'#|http', s):
                return False
        if c['device'] == 'ladder' and not (2 <= len(c.get('items') or []) <= 8):
            return False
        if c['device'] == 'panels' and len(c.get('pair') or []) != 2:
            return False
        if c['device'] != 'ladder' and c['device'] != 'panels' and not (c.get('line') or '').strip():
            return False
    return True


def write_story(req, text='', seed=1, bars=8, notes=''):
    req = re.sub(r'\s+', ' ', req.strip())
    try:
        s = claude_story(req, text, seed, bars, notes)
        if s and valid(s):
            return s
        if s:
            print('story: Claude story failed the checks, using the template', file=sys.stderr)
    except Exception as e:   # no network, no key, a refusal, a bad answer: the template still writes a story
        print(f'story: Claude not used ({type(e).__name__}), using the template', file=sys.stderr)
    s = template_story(req, seed)
    assert valid(s), s
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--request', required=True)
    ap.add_argument('--text', default='')
    ap.add_argument('--seed', default='1')
    ap.add_argument('--bars', type=int, default=8)
    ap.add_argument('--notes', default='')
    a = ap.parse_args()
    print(json.dumps(write_story(a.request, a.text, a.seed, a.bars, a.notes), ensure_ascii=False))


if __name__ == '__main__':
    main()
