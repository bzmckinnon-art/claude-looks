"""
Understand a customer's order. Anything the system can't act on is turned into a question for the
customer ("Can you give an example for me?") instead of a guess.

  read_notes("make it 10 seconds, faster cuts") -> {'seconds': 10.0, 'type': 'rapid', 'transition': None, 'question': None}
"""
import re

EXAMPLES = '“make it 10 seconds”, “faster cuts”, “slower cuts”, “lots of overlays”, “no overlay cards”, “no blur”'
FILLER = re.compile(r"\b(please|pls|plz|thanks|thank you|thx|can you|could you|i want|i'd like|id like|i would like|"
                    r"make|it|the|a|an|edit|video|to|be|is|of|my|me|for|with|just|so|and|also|but|keep|use|have|"
                    r"should|would|really|very|bit|little|more|less|lot|lots|some|kinda|kind|abit|ok|okay|hey|hi|"
                    r"cuts?|clips?|cards?|overlays?|transitions?|pace|pacing|speed|on|in|at|all|only|no|without)\b", re.I)


def parse_length(n):
    m = re.search(r'\b(\d{1,2}):(\d{2})\b', n)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2)), m.group(0)
    m = re.search(r'(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b', n)
    if m:
        return float(m.group(1)), m.group(0)
    m = re.search(r'(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes)\b', n)
    if m:
        return float(m.group(1)) * 60, m.group(0)
    m = re.search(r'(?:length|long|duration)\D{0,12}(\d+(?:\.\d+)?)', n)
    if m:
        return float(m.group(1)), m.group(0)
    return None, None


INTENTS = [
    ('type', 'rapid', r'\b(fast(er)?|quick(er)?|rapid|more cuts|more clips|speed (it )?up|hype|intense)\b'),
    ('type', 'slow-burn', r'\b(slow(er)?|calm(er)?|fewer cuts|less cuts|chill|relaxed)\b'),
    ('type', 'montage', r'\b(no (overlay|overlays|cards?|stack)|without (the )?(overlay|overlays|cards?)|full ?screen( clips)? only)\b'),
    ('transition', 'none', r'\b(no blur|without blur|hard cuts?|no transitions?|clean cuts?)\b'),
    ('overlays', 'heavy', r'\b(hella|lots of|lot of|loads of|tons of|so many|many|more|heavy|extra|max|maximum|crazy|insane|a ton of)'
                          r' (photo )?(overlays?|cards?)\b|\b(overlays?|cards?) (everywhere|throughout|the whole (time|way|edit|song)|all (the )?way through)\b'),
    ('sync', 'music', r'\b(that |which )?(shift|shifts|move|moves|change|changes|switch|switches|go|goes|hit|hits)'
                      r' (with|to|on) (the )?(music|beat|beats|song|sound|rhythm)\b'),
    ('length_word', 'full', r'\b(full song|whole song|entire song|full length)\b'),
]


LABEL = {'rapid': 'faster cuts', 'slow-burn': 'slower cuts', 'montage': 'no overlay cards', 'none': 'no blur',
         'heavy': 'lots of overlays', 'music': 'cuts with the music'}


T = r'(\d{1,2}:\d{2}|\d+(?:\.\d+)?)\s*(?:seconds?\b|secs?\b|s\b)?'
SONG_START = re.compile(r'\b(?:start|begin|starts|begins|starting|beginning)\s+(?:the\s+|my\s+)?(?:song|sound|audio|music|it|edit|video)?\s*'
                        r'(?:from|at)\s+' + T + r'(?:\s+(?:in(?:to)?|of)\s+(?:the\s+)?(?:song|sound|audio|music|video))?', re.I)
SONG_END = re.compile(r'\b(?:end|ends|ending|stop|stops|finish|finishes|cut)\s+(?:the\s+|my\s+)?(?:song|sound|audio|music|it|edit|video)?\s*'
                      r'(?:at|by|on)\s+' + T, re.I)
SONG_FROM_TO = re.compile(r'\b(?:use\s+(?:the\s+)?(?:song|sound|audio)\s+)?from\s+' + T + r'\s*(?:to|until|till|-)\s*' + T, re.I)


def _secs(t):
    if ':' in t:
        m, s = t.split(':')
        return int(m) * 60 + int(s)
    return float(t)


def parse_song_range(n):
    """Which part of the song to use: "start the song from 13 seconds ... end it at 25 seconds", "from 0:13 to 0:25".
    -> (start, end, text with those phrases taken out); start / end None when not asked."""
    start = end = None
    m = SONG_FROM_TO.search(n)
    if m:
        start, end = _secs(m.group(1)), _secs(m.group(2))
        n = n.replace(m.group(0), ' ')
    m = SONG_START.search(n)
    if m:
        start = _secs(m.group(1)); n = n.replace(m.group(0), ' ')
    m = SONG_END.search(n)
    if m:
        end = _secs(m.group(1)); n = n.replace(m.group(0), ' ')
    return start, end, n


def read_notes(notes):
    out = {'seconds': None, 'type': None, 'transition': None, 'overlays': None, 'sync': None, 'question': None,
           'song_start': None, 'song_end': None, 'bpm': None}
    if not notes or not notes.strip():
        return out
    n = notes.strip().lower()
    out['song_start'], out['song_end'], n = parse_song_range(n)
    m = re.search(r"(?:\b(?:the\s+)?(?:song|track|sound|beat|music|it)(?:\s+is|'s|s)?(?:\s+at)?\s+)?"
                  r"(?:\b(\d{2,3}(?:\.\d+)?)\s*bpm\b|\bbpm\s*(?:is|of|=|:)?\s*(\d{2,3}(?:\.\d+)?)\b)", n)
    if m:   # the customer knows the song's tempo ("it's 116 bpm"): the beat grid follows it
        out['bpm'] = float(m.group(1) or m.group(2)); n = n.replace(m.group(0), ' ')
        if not 50 <= out['bpm'] <= 220:
            out['question'] = f'{out["bpm"]:g} BPM doesn’t look right for a song. Can you give an example for me, like “the song is 120 bpm”?'
            return out
    if out['song_start'] is not None and out['song_end'] is not None and out['song_end'] <= out['song_start']:
        out['question'] = (f'Your notes start the song at {out["song_start"]:g} seconds and end it at {out["song_end"]:g} seconds. '
                           f'Can you give an example for me of the part you want, like “start the song from 13 seconds and end it at 25 seconds”?')
        return out
    unknown = []
    for clause in re.split(r'[,.;!?\n]+|\band\b|\bbut\b', n):
        c = clause.strip()
        if not c:
            continue
        understood = False
        sec, hit = parse_length(c)
        if sec is not None:
            out['seconds'] = sec; understood = True
            c = c.replace(hit, ' ')
        for key, val, pat in INTENTS:
            m = re.search(pat, c)
            if m:
                if key != 'length_word':
                    if out[key] and out[key] != val:
                        out['question'] = (f'Your notes ask for both {LABEL[out[key]]} and {LABEL[val]}. Which one do you want? '
                                           f'Can you give an example for me, like {EXAMPLES}?')
                        return out
                    out[key] = val
                understood = True
                c = c.replace(m.group(0), ' ')
        if FILLER.sub(' ', re.sub(r"[^a-z0-9' ]", ' ', c)).strip():
            unknown.append(clause.strip())
    if out['seconds'] is not None and not (1 <= out['seconds'] <= 600):
        out['question'] = f'How long should the video be? {out["seconds"]:g} seconds isn’t possible. Can you give an example for me, like “make it 10 seconds”?'
    elif unknown:
        out['question'] = (f'I didn’t understand “{unknown[0]}” in your notes. Can you give an example for me? '
                           f'I can do things like {EXAMPLES}.')
    return out


# Never used anywhere in an edit (user rule 2026-12-14): Elliot Rodger and anything glorifying him, and the
# racist slurs seen in inspiration edits. Checked on the requested edit, the on-screen text and the notes, and
# on every Pinterest pin's text (engine/fetch_pinterest.py).
BANNED = re.compile(r"elliot+\s*rodger|\brodger\b|\belliot+\b|supreme\s*gentleman|\bE\.?R\.?\b(?=[^a-z]|$)|"
                    r"\binkwell|\bwasians?\b|\bcurry\s*cel|\bricecel|\bethnicel|"
                    r"\b(go|going|went)\s+e\.?r\b|\bsaint\s+elliot+", re.I)
BANNED_MSG = ('I can’t make an edit with that. Your {where} mentions something the edits never use '
              '(Elliot Rodger, or a slur). Can you change it?')


def check_banned(text, where):
    """-> a message for the customer if text has banned content, else None."""
    if text and BANNED.search(text):
        return BANNED_MSG.format(where=where)
    return None


TOPIC = re.compile(r"\b(genetic|genetics|genes?|dna|lottery|looks|looksism|lookism|looksmax\w*|blackpill|jaw\w*|eyes?|canthal|"
                   r"hunter|faces?|facial|beauty|ugly|pretty|attractive\w*|mog\w*|halo|height|bones?|bone structure|skull|"
                   r"ratings?|ratio|symmetry|aesthetic\w*|features?|glow ?up|truth|reality|life|lifefuel|over|cope|"
                   r"privilege|chad|stacy|becky|normie|nt|ltn|htn|psl)\b", re.I)


def is_topic(request):
    """Genetics style: is the requested edit a topic (shown with looksism faces) rather than a person?"""
    return bool(TOPIC.search(request or ''))


STYLE_RE = re.compile(r"^[A-Za-z0-9 .'&-]{2,60}$")


def check_style(style):
    s = (style or '').strip()
    if not s:
        return 'What should the edit be about? Can you give an example for me of who or what you want, like a person’s full name?'
    if not STYLE_RE.match(s):
        return 'Can you type the requested edit with letters and numbers only? Can you give an example for me?'
    if len(re.sub(r'[^a-z]', '', s.lower())) < 2:
        return 'I’m not sure who that is. Can you give an example for me of who or what you want, like a person’s full name?'
    return None
