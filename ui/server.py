#!/usr/bin/env python3
"""
Order form for the Looks Edit Engine.

  python3 ui/server.py            -> open http://localhost:8080

The page sends the song file plus the order fields; the server runs engine/make_edit.py
(plan -> Pinterest fetch for the requested edit -> render) in the background and streams its log.
No dependencies beyond the engine's own.
"""
import json, os, re, subprocess, sys, threading, time, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'engine'))
import order as O

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, 'ui')
UPLOADS = os.path.join(ROOT, 'uploads')
ORDERS = os.path.join(ROOT, 'out', 'orders')
AUDIO_EXT = ('.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac', '.mp4', '.mov', '.webm')
MAX_UPLOAD = 60 * 1024 * 1024
VIDEO_EXT = ('.mp4', '.mov', '.webm', '.m4v')
EDIT_STYLES = ('basic', 'overlay', 'genetics', 'dissolve', 'split')
INSPO = {}   # token -> (path, time) for inspiration edits uploaded before the order
JOBS = {}
LOCK = threading.Lock()   # one render at a time (CPU bound)
PUBLIC = ('id', 'status', 'log', 'progress', 'error', 'question', 'video', 'style')


def run_job(job):
    with LOCK:
        job['status'] = 'running'
        cmd = [sys.executable, '-u', os.path.join(ROOT, 'engine', 'make_edit.py'),
               '--style', job['style'], '--song', job['song'], '--out', job['out'],
               '--text', job['text'], '--text-style', job['text_style'], '--notes', job['notes'], '--edit', job['edit']]
        if job.get('inspo'):
            cmd += ['--inspo', job['inspo']]
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in p.stdout:
            line = line.rstrip()
            if re.match(r'\s*rendering \d+%', line):
                job['progress'] = line.strip()
                continue
            job['log'].append(line)
            if not line.startswith(('  slot', '  card')):
                print(f"[{job['id']}] {line}", flush=True)   # shows in the host's logs
        p.wait()
        print(f"[{job['id']}] finished with exit code {p.returncode}", flush=True)
        ok = p.returncode == 0 and os.path.exists(job['out'])
        q = next((l[len('QUESTION: '):] for l in job['log'] if l.startswith('QUESTION: ')), '')
        job['status'] = 'done' if ok else ('question' if q else 'failed')
        job['question'] = q
        if not ok and not q:
            job['error'] = 'Something went wrong while making your edit. Please try again.'
        job['progress'] = ''
        for f in (job['song'], job.get('inspo')):   # uploads are not kept
            try:
                if f:
                    os.remove(f)
            except OSError:
                pass


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_video(self, path, jid):
        """Streams the file (no full read into memory) and answers Range requests, which phone browsers need to play it."""
        size = os.path.getsize(path)
        start, end = 0, size - 1
        r = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range', '').strip())
        if r and (r.group(1) or r.group(2)):
            if r.group(1):
                start = int(r.group(1)); end = min(int(r.group(2) or end), end)
            else:
                start = max(0, size - int(r.group(2)))
            if start > end:
                self.send_response(416); self.send_header('Content-Range', f'bytes */{size}'); self.end_headers(); return
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        else:
            self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if 'download' in self.path:
            self.send_header('Content-Disposition', f'attachment; filename="edit_{jid}.mp4"')
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path in ('/', '/index.html'):
            return self.send(200, open(os.path.join(UI, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
        m = re.fullmatch(r'/api/job/([a-f0-9]{12})', path)
        if m:
            j = JOBS.get(m.group(1))
            if not j:
                return self.send(404, {'error': 'no such order'})
            return self.send(200, {k: j.get(k, '') for k in PUBLIC})
        m = re.fullmatch(r'/fonts/([A-Za-z0-9-]+\.ttf)', path)
        if m and os.path.exists(os.path.join(ROOT, 'fonts', m.group(1))):
            return self.send(200, open(os.path.join(ROOT, 'fonts', m.group(1)), 'rb').read(), 'font/ttf')
        m = re.fullmatch(r'/video/([a-f0-9]{12})\.mp4', path)
        j = JOBS.get(m.group(1)) if m else None
        if j and j.get('status') == 'done' and os.path.exists(j['out']):
            return self.send_video(j['out'], m.group(1))
        self.send(404, {'error': 'not found'})

    def read_upload(self, n, path):
        with open(path, 'wb') as f:
            left = n
            while left:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        return left == 0

    def post_inspo(self):
        """An inspiration edit, uploaded on its own; the order then names it by its token."""
        name = os.path.basename(unquote(self.headers.get('X-Filename', 'inspo.mp4')))
        ext = os.path.splitext(name)[1].lower()
        n = int(self.headers.get('Content-Length', 0) or 0)
        if ext not in VIDEO_EXT or not n or n > MAX_UPLOAD:
            self.close_connection = True
            return self.send(400, {'error': 'Use an MP4, MOV or WEBM video under 60 MB for the inspiration edit.', 'field': 'inspo'})
        for t, (f, when) in list(INSPO.items()):   # forget ones never used in an order after an hour
            if time.time() - when > 3600:
                INSPO.pop(t, None)
                try:
                    os.remove(f)
                except OSError:
                    pass
        token = uuid.uuid4().hex[:16]
        os.makedirs(UPLOADS, exist_ok=True)
        path = os.path.join(UPLOADS, 'inspo_' + token + ext)
        if not self.read_upload(n, path):
            os.remove(path)
            return self.send(400, {'error': 'The inspiration edit didn’t finish uploading. Please try again.', 'field': 'inspo'})
        INSPO[token] = (path, time.time())
        self.send(200, {'inspo': token})

    def do_POST(self):
        if self.path == '/api/inspo':
            return self.post_inspo()
        if self.path != '/api/order':
            return self.send(404, {'error': 'not found'})
        try:
            order = json.loads(unquote(self.headers.get('X-Order', '')) or '{}')
        except ValueError:
            self.close_connection = True
            return self.send(400, {'error': 'Something went wrong with your order. Please try again.'})
        style = str(order.get('style', '')).strip()
        name = os.path.basename(str(order.get('filename', 'song.mp3')))
        ext = os.path.splitext(name)[1].lower()
        n = int(self.headers.get('Content-Length', 0) or 0)
        style = re.sub(r'\s+', ' ', style)
        text_style = str(order.get('text_style', 'normal'))

        def refuse(body, code=400):
            if n > MAX_UPLOAD:
                self.close_connection = True
            else:
                left = n
                while left > 0:   # read the upload so the browser gets the answer, not a broken connection
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            return self.send(code, body)
        sq = O.check_style(style) or O.check_banned(style, 'requested edit')
        tq = O.check_banned(str(order.get('text', '')), 'text on screen')
        q = sq or tq or O.check_banned(str(order.get('notes', '')), 'notes') \
            or O.read_notes(str(order.get('notes', '')))['question']
        if q:   # ask the customer before anything runs
            return refuse({'question': q, 'field': 'style' if sq else 'text' if tq else 'notes'}, 200)
        if not n:
            return refuse({'error': 'Import a song for your edit.', 'field': 'song'})
        if ext not in AUDIO_EXT:
            return refuse({'error': 'That file type isn’t supported. Use MP3, WAV, M4A, AAC, OGG, FLAC, MP4, MOV or WEBM.', 'field': 'song'})
        if n > MAX_UPLOAD:
            return refuse({'error': 'That file is over 60 MB. Please use a shorter or compressed file.', 'field': 'song'})
        if text_style != 'normal':
            return refuse({'error': 'Unknown text style.'})
        edit = str(order.get('edit', 'overlay'))
        if edit not in EDIT_STYLES:
            return refuse({'error': 'Pick an edit style.'})
        inspo = None
        if order.get('inspo'):
            inspo = INSPO.pop(str(order['inspo']), (None, 0))[0]
            if not inspo or not os.path.exists(inspo):
                return refuse({'error': 'Your inspiration edit expired. Please add it again.', 'field': 'inspo'})
        jid = uuid.uuid4().hex[:12]
        os.makedirs(UPLOADS, exist_ok=True)
        os.makedirs(ORDERS, exist_ok=True)
        song = os.path.join(UPLOADS, jid + ext)
        self.read_upload(n, song)
        job = {'id': jid, 'status': 'queued', 'log': [], 'progress': '', 'error': '', 'question': '', 'video': f'/video/{jid}.mp4',
               'style': style, 'song': song, 'text': str(order.get('text', ''))[:200], 'text_style': text_style,
               'notes': str(order.get('notes', ''))[:500], 'out': os.path.join(ORDERS, jid + '.mp4'), 'created': time.time(),
               'inspo': inspo, 'edit': edit}
        JOBS[jid] = job
        threading.Thread(target=run_job, args=(job,), daemon=True).start()
        self.send(200, {'id': jid})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))
    print(f'Looks Edit Engine order form: http://localhost:{port}')
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()
