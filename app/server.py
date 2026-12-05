import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .processing import (FIELDS, MONEY, concept_vector, cosine, extract, near, normalize,
                         read_document, validate)

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv('DOCLEDGER_DATA', ROOT / 'data')).resolve()
SUFFIXES = {'.pdf', '.jpg', '.jpeg', '.png', '.tif', '.tiff', '.xlsx', '.xls', '.csv'}
MAX_UPLOAD = 100 * 1024 ** 2
MAX_JSON = 2 * 1024 ** 2
LOG = logging.getLogger('docledger')
WAKE = threading.Event()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@contextmanager
def db():
    connection = sqlite3.connect(DATA / 'ledger.db', timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    try:
        with connection:
            yield connection
    finally:
        connection.close()


@contextmanager
def workspace_lock(path):
    with path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt

            # Windows can lock a byte range beyond end-of-file.
            lock.seek(0)
            acquire = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            acquire = lambda: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(lock, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            raise SystemExit(f'Could not lock {path}. Stop the other DocLedger server or check directory permissions.') from error
        try:
            yield
        finally:
            release()


def init():
    (DATA / 'uploads').mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript((ROOT / 'app/schema.sql').read_text())


def event(con, identifier, action, message):
    con.execute('INSERT INTO events(document_id,created_at,action,message) VALUES(?,?,?,?)',
                (identifier, now(), action, message))


def index_document(con, identifier, name, source, result):
    extracted = ' '.join(str(value) for value in result.values() if value)
    con.execute('DELETE FROM documents_fts WHERE document_id=?', (identifier,))
    con.execute('INSERT INTO documents_fts VALUES(?,?,?,?)', (identifier, name, source, extracted))
    vector = concept_vector(' '.join((name, source, extracted)))
    supplier = (result['supplier_name'] or '').casefold()
    invoice = (result['invoice_number'] or '').casefold()
    identity = json.dumps([' '.join(supplier.split()), ''.join(invoice.split())]) if supplier and invoice else None
    con.execute('UPDATE documents SET vector=?, identity=? WHERE id=?',
                (json.dumps(vector), identity, identifier))


def worker():
    while True:
        try:
            with db() as con:
                con.execute('BEGIN IMMEDIATE')
                job = con.execute("SELECT id,name,suffix FROM documents WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
                if job:
                    con.execute("UPDATE documents SET status='processing', updated_at=? WHERE id=?", (now(), job['id']))
                    event(con, job['id'], 'processing', 'Reading source document')
            if not job:
                WAKE.wait(1)
                WAKE.clear()
                continue
            process(job)
        except Exception:
            LOG.exception('Worker loop failed')
            time.sleep(2)


def process(job):
    identifier = job['id']
    started = time.perf_counter()
    try:
        def progress(done, total):
            with db() as con:
                con.execute('UPDATE documents SET units_done=?,units_total=?,updated_at=? WHERE id=?',
                            (done, total, now(), identifier))

        source = read_document(str(DATA / 'uploads' / identifier), job['suffix'], progress)
        result, engine, warnings = extract(source, job['suffix'])
        issues = validate(result) + warnings
        with db() as con:
            con.execute("""UPDATE documents SET status='completed',source_text=?,result=?,issues=?,engine=?,
                        duration_ms=?,updated_at=? WHERE id=?""",
                        (source, json.dumps(result), json.dumps(issues), engine,
                         round((time.perf_counter() - started) * 1000), now(), identifier))
            index_document(con, identifier, job['name'], source, result)
            event(con, identifier, 'completed', f'{len(issues)} extraction or validation findings')
    except Exception as error:
        LOG.warning('Job %s failed (%s)', identifier, type(error).__name__)
        reason = 'Could not read the file. Check its format, integrity and encryption.'
        if isinstance(error, FileNotFoundError):
            reason = ('Tesseract executable is missing. Install Tesseract or set TESSERACT_CMD.'
                      if (DATA / 'uploads' / identifier).is_file() else 'Source file is missing.')
        if isinstance(error, TimeoutError) or type(error).__name__ == 'TimeoutExpired':
            reason = 'OCR exceeded the time limit for one page.'
        if type(error) is ValueError and str(error).startswith(('Workbook', 'Sheet', 'PDF must', 'Image exceeds', 'Extracted text')):
            reason = str(error)
        with db() as con:
            con.execute("UPDATE documents SET status='failed',error=?,duration_ms=?,updated_at=? WHERE id=?",
                        (reason, round((time.perf_counter() - started) * 1000), now(), identifier))
            event(con, identifier, 'failed', reason)


def duplicates(con, row):
    if row['status'] != 'completed':
        return []
    return [dict(match) for match in con.execute("""
        SELECT id,name FROM documents WHERE id<>? AND status='completed'
        AND (sha256=? OR (identity IS NOT NULL AND identity=?)) ORDER BY created_at,id LIMIT 25
        """, (row['id'], row['sha256'], row['identity']))]


def view(con, row, detail=False):
    out = dict(row)
    for field in ('source_text', 'vector', 'sha256', 'identity'):
        out.pop(field, None)
    out['result'] = json.loads(out['result']) if out.get('result') else None
    out['issues'] = json.loads(out['issues'])
    out['duplicates'] = duplicates(con, row)
    if out['duplicates']:
        out['issues'].append('Possible duplicate invoice')
    out['needs_review'] = out['status'] == 'completed' and bool(out['issues'])
    if detail:
        out['text_preview'] = row['source_text'][:40_000] if row['source_text'] else ''
        out['text_truncated'] = len(row['source_text'] or '') > 40_000
        out['history'] = [dict(item) for item in con.execute(
            'SELECT created_at,action,message FROM events WHERE document_id=? ORDER BY id DESC LIMIT 100', (row['id'],))]
    else:
        out['invoice_number'] = (out.pop('result') or {}).get('invoice_number')
    return out


def list_docs(con, params):
    query = params.get('q', [''])[0].strip()[:200]
    mode = params.get('mode', ['keyword'])[0]
    status = params.get('status', [''])[0]
    try:
        offset = max(0, min(100_000, int(params.get('offset', ['0'])[0])))
    except ValueError:
        raise Problem(400, 'Invalid offset')
    statuses = {'queued', 'processing', 'completed', 'failed', ''}
    if status not in statuses or mode not in {'keyword', 'semantic'}:
        raise Problem(400, 'Invalid status or search mode')
    rows = []
    if query and mode == 'semantic':
        target = concept_vector(query)
        scores = [(cosine(target, json.loads(row['vector'])), row['id']) for row in con.execute(
            "SELECT id,vector FROM documents WHERE vector IS NOT NULL AND (?='' OR status=?)", (status, status))]
        matches = sorted((pair for pair in scores if pair[0] > 0), reverse=True)[offset:offset + 51]
        rows = [con.execute('SELECT * FROM documents WHERE id=?', (identifier,)).fetchone() for _, identifier in matches]
    elif query:
        words = re.findall(r'\w+', query)[:15]
        if words:
            expression = ' AND '.join(f'"{word}"*' for word in words)
            rows = con.execute("""SELECT d.* FROM documents d WHERE (?='' OR d.status=?)
                AND (instr(lower(d.name), lower(?)) > 0 OR d.id IN
                    (SELECT document_id FROM documents_fts WHERE documents_fts MATCH ?))
                ORDER BY d.created_at DESC,d.id DESC LIMIT 51 OFFSET ?""",
                (status,status,query,expression,offset)).fetchall()
    else:
        rows = con.execute("""SELECT * FROM documents WHERE (?='' OR status=?)
                              ORDER BY created_at DESC,id DESC LIMIT 51 OFFSET ?""", (status, status, offset)).fetchall()
    return {'documents': [view(con, row) for row in rows[:50]], 'has_more': len(rows) > 50}


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class Handler(BaseHTTPRequestHandler):
    server_version = 'DocLedger'

    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def log_message(self, format, *args):
        LOG.info('%s %s', self.command, self.path.split('?')[0])

    def response(self, status, body, mime='application/json'):
        content = json.dumps(body, allow_nan=False).encode() if mime == 'application/json' else body
        self.send_response(status)
        origin = self.headers.get('Origin')
        if origin and origin in self.server.origins:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        if content:
            self.wfile.write(content)

    def do_OPTIONS(self):
        if self.headers.get('Origin') not in self.server.origins:
            return self.response(403, {'error': 'Origin is not allowed'})
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
        self.send_header('Access-Control-Allow-Methods', 'GET,POST,PATCH,OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Authorization,Content-Type')
        self.send_header('Vary', 'Origin')
        self.end_headers()

    def content_length(self, max_size):
        try:
            size = int(self.headers.get('Content-Length', ''))
        except ValueError:
            raise Problem(411, 'Content-Length is required')
        if not 1 <= size <= max_size:
            raise Problem(413, f'Body must contain 1 to {max_size} bytes')
        return size

    def body_json(self):
        try:
            data = json.loads(self.rfile.read(self.content_length(MAX_JSON)))
            if isinstance(data, dict):
                return data
        except (ValueError, UnicodeError):
            pass
        raise Problem(400, 'Expected a JSON object')

    def upload(self, filename):
        filename = re.split(r'[/\\]', filename)[-1].strip()
        suffix = Path(filename).suffix.lower()
        if not filename or len(filename) > 240 or any(ord(char) < 32 for char in filename):
            raise Problem(400, 'Invalid filename')
        if suffix not in SUFFIXES:
            raise Problem(415, 'Unsupported extension')
        remaining = self.content_length(MAX_UPLOAD)
        size = remaining
        identifier = uuid.uuid4().hex
        path = DATA / 'uploads' / identifier
        sha = hashlib.sha256()
        try:
            with path.open('xb') as target:
                while remaining:
                    chunk = self.rfile.read(min(remaining, 1024 ** 2))
                    if not chunk:
                        raise Problem(400, 'Incomplete upload')
                    sha.update(chunk)
                    target.write(chunk)
                    remaining -= len(chunk)
                target.flush()
                os.fsync(target.fileno())
            with db() as con:
                timestamp = now()
                con.execute("""INSERT INTO documents(id,name,suffix,size_bytes,sha256,status,created_at,updated_at)
                           VALUES(?,?,?,?,?,'queued',?,?)""",
                            (identifier, filename, suffix, size, sha.hexdigest(), timestamp, timestamp))
                event(con, identifier, 'queued', 'Upload received')
        except Exception:
            path.unlink(missing_ok=True)
            raise
        WAKE.set()
        return self.response(202, {'id': identifier, 'status': 'queued'})

    def compare(self, con, params):
        ids = [params.get(field, [''])[0] for field in ('left', 'right')]
        if ids[0] == ids[1]:
            raise Problem(400, 'Select two different documents')
        docs = [con.execute('SELECT * FROM documents WHERE id=?', (identifier,)).fetchone() for identifier in ids]
        if any(row is None or row['status'] != 'completed' for row in docs):
            raise Problem(404, 'Both documents must have completed processing')
        a, b = [json.loads(row['result']) for row in docs]
        checks = []
        for field in FIELDS:
            left, right = a[field], b[field]
            if left in (None, []) or right in (None, []):
                state = 'missing'
            else:
                if field in MONEY:
                    same = near(left, right) if a['currency'] == b['currency'] and a['currency'] else None
                elif field == 'line_items':
                    canonical = lambda rows: sorted(json.dumps(item, sort_keys=True).casefold() for item in rows)
                    same = canonical(left) == canonical(right)
                else:
                    same = ' '.join(left.casefold().split()) == ' '.join(right.casefold().split())
                state = 'unverified' if same is None else 'match' if same else 'mismatch'
            checks.append({'field': field, 'left': left, 'right': right, 'status': state})
        self.response(200, {'fields': checks})

    def api(self, method, path, params):
        expected = ('Bearer ' + self.server.token).encode()
        supplied = self.headers.get('Authorization', '').encode()
        if not hmac.compare_digest(supplied, expected):
            raise Problem(401, 'Enter a valid workspace access token')
        if path == '/api/documents':
            if method == 'POST':
                return self.upload(params.get('name', [''])[0])
            if method == 'GET':
                with db() as con:
                    return self.response(200, list_docs(con, params))
        if path == '/api/compare' and method == 'GET':
            with db() as con:
                return self.compare(con, params)
        match = re.fullmatch(r'/api/documents/([0-9a-f]{32})(/retry|/status|/text)?', path)
        if not match:
            raise Problem(404, 'Endpoint not found')
        identifier, action = match.groups()
        payload = self.body_json() if method == 'PATCH' and action is None else None
        with db() as con:
            if method in {'PATCH', 'POST'}:
                con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT * FROM documents WHERE id=?', (identifier,)).fetchone()
            if row is None:
                raise Problem(404, 'Document not found')
            if method == 'GET':
                if action == '/status':
                    return self.response(200, {key: row[key] for key in
                        ('id','status','units_done','units_total','error','updated_at')})
                if action == '/text':
                    return self.response(200, (row['source_text'] or '').encode(), 'text/plain; charset=utf-8')
                if action is None:
                    return self.response(200, view(con, row, True))
            if method == 'PATCH' and action is None:
                if row['status'] != 'completed':
                    raise Problem(409, 'Only completed results can be corrected')
                if payload.get('revision') != row['revision']:
                    raise Problem(409, 'Result changed. Reload it before editing.')
                patch = payload.get('result')
                if not isinstance(patch, dict) or not patch or set(patch) - set(FIELDS):
                    raise Problem(400, 'Provide one or more supported result fields')
                merged = json.loads(row['result'])
                merged.update(patch)
                corrected = normalize(merged)
                event(con, identifier, 'corrected', 'Edited fields: ' + ', '.join(sorted(patch)))
                con.execute('UPDATE documents SET result=?,issues=?,revision=revision+1,updated_at=? WHERE id=?',
                            (json.dumps(corrected), json.dumps(validate(corrected)), now(), identifier))
                index_document(con, identifier, row['name'], row['source_text'], corrected)
                result = view(con, con.execute('SELECT * FROM documents WHERE id=?', (identifier,)).fetchone(), True)
                con.commit()
                return self.response(200, result)
            if method == 'POST' and action == '/retry':
                if row['status'] != 'failed':
                    raise Problem(409, 'Only failed jobs can be retried')
                con.execute("""UPDATE documents SET status='queued',error=NULL,units_done=0,units_total=0,
                            duration_ms=NULL,updated_at=? WHERE id=?""", (now(), identifier))
                event(con, identifier, 'queued', 'Retry requested')
                con.commit()
                WAKE.set()
                return self.response(202, {'id': identifier, 'status': 'queued'})
        raise Problem(405, 'Method is not allowed')

    def dispatch(self):
        parsed = urlsplit(self.path)
        path, params = parsed.path, parse_qs(parsed.query)
        try:
            if path == '/health' and self.command == 'GET':
                return self.response(200, {'status': 'ok'})
            if path.startswith('/api/'):
                return self.api(self.command, path, params)
            static = {'/': ('index.html','text/html'), '/style.css': ('style.css','text/css'),
                      '/bundle.js': ('bundle.js','text/javascript'), '/config.js': ('config.js','text/javascript')}
            if self.command == 'GET' and path in static:
                file, mime = static[path]
                target = ROOT / 'dist' / file
                if not target.is_file():
                    raise Problem(503, 'Build the web interface with npm ci and npm run build')
                return self.response(200, target.read_bytes(), mime)
            raise Problem(404, 'Endpoint not found')
        except Problem as error:
            self.response(error.status, {'error': error.message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            LOG.exception('Request failed')
            self.response(500, {'error': 'Unexpected server error'})

    do_GET = do_POST = do_PATCH = dispatch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=int(os.getenv('PORT', '8000')))
    parser.add_argument('--demo', action='store_true', help='Loopback-only instance with test credentials')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    token = 'docledger-demo' if args.demo else os.getenv('DOCLEDGER_TOKEN', '')
    if not args.demo and len(token) < 32:
        parser.error('Set DOCLEDGER_TOKEN to a random secret of at least 32 characters')
    DATA.mkdir(parents=True, exist_ok=True)
    with workspace_lock(DATA / 'server.lock'):
        init()
        with db() as con:
            interrupted = con.execute("SELECT id FROM documents WHERE status='processing'").fetchall()
            for row in interrupted:
                con.execute("UPDATE documents SET status='queued',units_done=0,units_total=0,updated_at=? WHERE id=?",
                            (now(), row['id']))
                event(con, row['id'], 'queued', 'Recovered an interrupted attempt')
        with ThreadingHTTPServer(('127.0.0.1' if args.demo else '0.0.0.0', args.port), Handler) as server:
            server.token = token
            server.origins = {origin.strip().rstrip('/') for origin in os.getenv('DOCLEDGER_ORIGINS', '').split(',') if origin.strip()}
            threading.Thread(target=worker, daemon=True).start()
            LOG.info('DocLedger listening on port %s', args.port)
            server.serve_forever()


if __name__ == '__main__':
    main()
