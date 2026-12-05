import base64
import datetime
import hashlib
import ipaddress
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask, Response, abort, jsonify, redirect, render_template, request,
    send_from_directory, session, url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from ai.scoring import CreditModel, nin_ok, num

BASE = Path(__file__).resolve().parent
APP_ENV = os.environ.get('LOANBRIDGE_ENV', 'development').strip().lower()
if APP_ENV not in ('development', 'production'):
    raise RuntimeError('LOANBRIDGE_ENV must be development or production')
IS_VERCEL = bool(os.environ.get('VERCEL'))
IS_SERVERLESS = IS_VERCEL

PUBLIC_URL_VALUE = os.environ.get('LOANBRIDGE_PUBLIC_URL', '').strip()
PUBLIC_URL = ''
if PUBLIC_URL_VALUE:
    parsed_public_url = urlsplit(PUBLIC_URL_VALUE)
    try:
        public_port = parsed_public_url.port
    except ValueError as error:
        raise RuntimeError('LOANBRIDGE_PUBLIC_URL must contain a valid HTTPS origin') from error
    public_hostname = (parsed_public_url.hostname or '').lower().rstrip('.')
    if (parsed_public_url.scheme != 'https' or not public_hostname
            or parsed_public_url.username or parsed_public_url.password
            or parsed_public_url.path not in ('', '/') or parsed_public_url.query
            or parsed_public_url.fragment or public_port == 0
            or public_hostname == 'localhost'
            or public_hostname.endswith(('.localhost', '.local', '.internal',
                                         '.test', '.example', '.invalid'))):
        raise RuntimeError('LOANBRIDGE_PUBLIC_URL must be an HTTPS origin without a path')
    try:
        public_ip = ipaddress.ip_address(public_hostname)
    except ValueError:
        public_ip = None
    if public_ip is not None and not public_ip.is_global:
        raise RuntimeError('LOANBRIDGE_PUBLIC_URL must use a public IP address')
    PUBLIC_URL = f'https://{parsed_public_url.netloc}'
elif APP_ENV == 'production':
    raise RuntimeError('LOANBRIDGE_PUBLIC_URL is required in production')


def configured_directory(variable, default):
    value = os.environ.get(variable)
    if APP_ENV == 'production' and not IS_SERVERLESS and not value:
        raise RuntimeError(f'{variable} is required in production')
    path = Path(value).expanduser() if value else default
    if APP_ENV == 'production' and not IS_SERVERLESS and not path.is_absolute():
        raise RuntimeError(f'{variable} must be an absolute path in production')
    path = path.resolve()
    if IS_SERVERLESS:
        temporary_root = Path('/tmp').resolve()
        if path != temporary_root and temporary_root not in path.parents:
            raise RuntimeError(
                f'{variable} must point inside /tmp in a Vercel serverless deployment'
            )
    if APP_ENV == 'production' and (path == BASE or BASE in path.parents):
        raise RuntimeError(f'{variable} must be outside the application directory')
    return path


if IS_SERVERLESS:
    if os.environ.get('LOANBRIDGE_ALLOW_EPHEMERAL_STORAGE') != '1':
        raise RuntimeError(
            'Serverless deployment requires persistent external storage. '
            'Set LOANBRIDGE_ALLOW_EPHEMERAL_STORAGE=1 only for a disposable demo.'
        )
    DATA = configured_directory(
        'LOANBRIDGE_DATA_DIR',
        Path('/tmp') / 'loanbridge-data',
    )
else:
    DATA = configured_directory('LOANBRIDGE_DATA_DIR', BASE / 'data')
UPLOADS = DATA / 'uploads'
DB_FILE = DATA / 'applications.json'
if IS_SERVERLESS:
    CERT_DIR = configured_directory(
        'LOANBRIDGE_STATE_DIR',
        Path('/tmp') / 'loanbridge-state',
    )
else:
    DEFAULT_STATE_DIR = Path(os.environ.get(
        'LOCALAPPDATA', str(Path.home() / '.local' / 'share'))) / 'LoanBridge'
    CERT_DIR = configured_directory('LOANBRIDGE_STATE_DIR', DEFAULT_STATE_DIR)
AUTH_FILE = CERT_DIR / 'lender-auth.json'
SECRET_KEY_FILE = CERT_DIR / 'flask-secret.key'
if APP_ENV == 'production' and (
        DATA == CERT_DIR or DATA in CERT_DIR.parents or CERT_DIR in DATA.parents):
    raise RuntimeError('Production data and state directories must be separate')
APP_PORT = int(os.environ.get('PORT', '5000'))
if not 1 <= APP_PORT <= 65535:
    raise RuntimeError('PORT must be between 1 and 65535')
PROXY_HOPS = int(os.environ.get('LOANBRIDGE_PROXY_HOPS', '0'))
if not 0 <= PROXY_HOPS <= 10:
    raise RuntimeError('LOANBRIDGE_PROXY_HOPS must be between 0 and 10')
if APP_ENV == 'production' and PROXY_HOPS == 0:
    raise RuntimeError('LOANBRIDGE_PROXY_HOPS must be set for the trusted HTTPS reverse proxy')


def ensure_private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if APP_ENV == 'production' and os.name != 'nt':
        path.chmod(0o700)


ensure_private_directory(DATA)
ensure_private_directory(UPLOADS)
ensure_private_directory(CERT_DIR)
if not DB_FILE.exists():
    DB_FILE.write_text('{}')
if IS_SERVERLESS:
    print(
        'WARNING: LoanBridge is using /tmp only. Application records, uploads, '
        'and local state are ephemeral and may be lost after a cold start.'
    )

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024
app.config.update(
    ENVIRONMENT=APP_ENV,
    PUBLIC_URL=PUBLIC_URL,
    TRUSTED_PROXY_HOPS=PROXY_HOPS,
    SESSION_COOKIE_NAME='loanbridge_session',
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE='Lax',
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=8),
)
if PROXY_HOPS:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=PROXY_HOPS)


def load_secret_key():
    ensure_private_directory(CERT_DIR)
    configured_key = os.environ.get('LOANBRIDGE_SECRET_KEY', '').strip()
    if configured_key:
        try:
            key = bytes.fromhex(configured_key)
        except ValueError:
            key = configured_key.encode('utf-8')
        if len(key) != 32:
            raise RuntimeError(
                'LOANBRIDGE_SECRET_KEY must be a 32-byte value or 64 hexadecimal characters'
            )
        return key
    if not SECRET_KEY_FILE.exists():
        SECRET_KEY_FILE.write_bytes(secrets.token_bytes(32))
    key = SECRET_KEY_FILE.read_bytes()
    if len(key) != 32:
        raise RuntimeError(f'Invalid Flask session key in {SECRET_KEY_FILE}')
    return key


app.secret_key = load_secret_key()

model = CreditModel()
lock = threading.Lock()
subscriber_lock = threading.Lock()
subscribers = set()
login_attempt_lock = threading.Lock()
login_attempts = {}

LENDERS = [
    {'name': 'Savannah Bank', 'min': 700, 'max': 20000000, 'rate': 18, 'income': 1500000},
    {'name': 'Pearl SACCO', 'min': 580, 'max': 8000000, 'rate': 22, 'income': 400000},
    {'name': 'Nile Microfinance', 'min': 500, 'max': 3000000, 'rate': 30, 'income': 200000},
    {'name': 'QuickCash Digital', 'min': 450, 'max': 1000000, 'rate': 42, 'income': 100000},
]
FIELDS = ['name', 'phone', 'nin', 'emp', 'income', 'debt', 'momo', 'amount', 'tenure', 'purpose', 'place']
ID_RE = re.compile(r'^[A-Z0-9]{5,10}$')
GPS_LIVE_WINDOW_MS = 60_000
MAX_ATTACHMENT_BYTES = 7 * 1024 * 1024
ATTACHMENT_TYPES = {
    'image/jpeg': ('jpg', lambda data: data.startswith(b'\xff\xd8\xff')),
    'image/png': ('png', lambda data: data.startswith(b'\x89PNG\r\n\x1a\n')),
    'image/webp': ('webp', lambda data: len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP'),
    'application/pdf': ('pdf', lambda data: data.startswith(b'%PDF-')),
}
IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/webp'}
ATTACHMENT_KINDS = {'g1_id', 'g1_holding', 'g2_id', 'g2_holding', 'lc1_letter'}
TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{43}$')


def now():
    return int(time.time() * 1000)


def load():
    return json.loads(DB_FILE.read_text())


def save(db):
    DB_FILE.write_text(json.dumps(db, indent=2))


def notify(app_id):
    with subscriber_lock:
        listeners = list(subscribers)
    for q, role, subscribed_app_id in listeners:
        if role == 'lender' or subscribed_app_id == app_id:
            q.put(app_id)


def csrf_token():
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


@app.context_processor
def inject_csrf_token():
    return {'csrf_token': csrf_token}


@app.before_request
def protect_state_changes():
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        expected = session.get('csrf_token', '')
        supplied = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token', '')
        if not expected or not secrets.compare_digest(str(expected), str(supplied)):
            abort(400, description='Invalid CSRF token')


@app.after_request
def add_security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Permissions-Policy'] = 'camera=(self), geolocation=(self)'
    return response


def is_lender():
    return session.get('role') == 'lender'


def require_lender():
    if not is_lender():
        abort(401)


def require_borrower(app_id):
    if session.get('role') != 'borrower' or session.get('application_id') != app_id:
        abort(404)


def require_application_access(app_id):
    if not is_lender():
        require_borrower(app_id)


def is_loopback_request():
    try:
        return ipaddress.ip_address(request.remote_addr).is_loopback
    except (TypeError, ValueError):
        return False


def local_setup_allowed():
    return app.config['ENVIRONMENT'] != 'production' and is_loopback_request()


def login_is_limited(remote_addr):
    current_time = time.monotonic()
    with login_attempt_lock:
        attempts = [t for t in login_attempts.get(remote_addr, []) if current_time - t < 900]
        login_attempts[remote_addr] = attempts
        return len(attempts) >= 5


def record_login_failure(remote_addr):
    with login_attempt_lock:
        login_attempts.setdefault(remote_addr, []).append(time.monotonic())


def lender_auth_configured():
    return bool(os.environ.get('LOANBRIDGE_LENDER_PASSWORD_HASH', '').strip()) or AUTH_FILE.exists()


def lender_password_hash():
    configured_hash = os.environ.get('LOANBRIDGE_LENDER_PASSWORD_HASH', '').strip()
    if configured_hash:
        return configured_hash
    if AUTH_FILE.exists():
        return json.loads(AUTH_FILE.read_text()).get('password_hash', '')
    return ''


def clean_guarantors(value):
    if not isinstance(value, list) or len(value) != 2:
        abort(400)
    guarantors = []
    for guarantor in value:
        if not isinstance(guarantor, dict):
            abort(400)
        cleaned = {}
        for field, limit in (('name', 100), ('phone', 40), ('nin', 20)):
            text = guarantor.get(field, '')
            if not isinstance(text, str) or len(text) > limit:
                abort(400)
            cleaned[field] = text.strip()
        guarantors.append(cleaned)
    return guarantors


def flags_of(a, everyone, unusual):
    out = []
    if not nin_ok(a.get('nin')):
        out.append('National ID number format is not valid')
    if not a.get('idTs'):
        out.append('National ID photo is missing')
    elif num(a.get('idQ')) < 15:
        out.append('National ID photo is blurry')
    if not a.get('selfieTs'):
        out.append('Selfie holding the ID is missing')
    elif num(a.get('selfieQ')) < 15:
        out.append('Selfie is blurry')
    if not a.get('loc'):
        out.append('No GPS location shared')
    nin = str(a.get('nin') or '').upper()
    if nin and any(o['id'] != a['id'] and str(o.get('nin') or '').upper() == nin for o in everyone):
        out.append('Same ID number appears in another application')
    if num(a.get('income')) and num(a.get('amount')) > num(a.get('income')) * 12:
        out.append('Loan is more than 12 months of income')
    if unusual:
        out.append('Application pattern is unusual compared with typical applicants')
    return out


def view(a, everyone):
    result = model.score(a)
    loc = a.get('loc') or {}
    location_age = now() - num(loc.get('t'))
    live = bool(a.get('live') and 0 <= location_age <= GPS_LIVE_WINDOW_MS)
    matches = sorted(
        [l for l in LENDERS if result['score'] >= l['min'] and num(a.get('amount')) <= l['max']
         and num(a.get('income')) >= l['income']],
        key=lambda l: l['rate'])
    public_application = {key: value for key, value in a.items() if key != 'tokenHash'}
    return {**public_application, 'live': live, 'result': result,
            'flags': flags_of(a, everyone, result['unusual']), 'matches': matches}


@app.get('/')
def home():
    return '<a href="/borrower">Borrower</a> | <a href="/lender">Lender</a>'


@app.get('/borrower')
def borrower_page():
    origin = app.config['PUBLIC_URL']
    if not origin:
        ip = app.config.get('LAN_IP') or lan_ip()
        origin = f'https://{ip}:{APP_PORT}'
    return render_template(
        'borrower.html',
        borrower_share_origin=origin,
    )


def new_borrower_application():
    access_token = secrets.token_urlsafe(32)
    app_id = secrets.token_hex(5).upper()
    with lock:
        db = load()
        while app_id in db:
            app_id = secrets.token_hex(5).upper()
        db[app_id] = {
            'id': app_id,
            'createdAt': now(),
            'updatedAt': now(),
            'status': 'draft',
            'tokenHash': hashlib.sha256(access_token.encode()).hexdigest(),
        }
        save(db)
    notify(app_id)
    csrf = session.get('csrf_token') or secrets.token_urlsafe(32)
    session.clear()
    session.update(role='borrower', application_id=app_id, csrf_token=csrf)
    session.permanent = True
    return jsonify(application_id=app_id, access_token=access_token)


@app.post('/api/borrower/start')
def borrower_start():
    return new_borrower_application()


@app.post('/api/borrower/open')
def borrower_open():
    body = request.get_json(silent=True) or {}
    token = body.get('access_token') if isinstance(body, dict) else None
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        abort(404)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with lock:
        db = load()
        application = next(
            (a for a in db.values()
             if secrets.compare_digest(str(a.get('tokenHash', '')), token_hash)),
            None)
    if application is None:
        abort(404)
    csrf = session.get('csrf_token') or secrets.token_urlsafe(32)
    session.clear()
    session.update(role='borrower', application_id=application['id'], csrf_token=csrf)
    session.permanent = True
    return jsonify(application_id=application['id'])


@app.get('/api/borrower/current')
def borrower_current():
    if session.get('role') != 'borrower':
        abort(401)
    app_id = session.get('application_id')
    with lock:
        if app_id not in load():
            abort(401)
    return jsonify(application_id=app_id)


@app.get('/lender/setup')
def lender_setup():
    if not local_setup_allowed():
        abort(404)
    if lender_auth_configured():
        return redirect(url_for('lender_login'))
    return render_template('lender_setup.html')


@app.post('/lender/setup')
def lender_setup_submit():
    if not local_setup_allowed():
        abort(404)
    password = request.form.get('password', '')
    confirmation = request.form.get('confirm_password', '')
    if len(password) < 12:
        return render_template('lender_setup.html', error='Use a password with at least 12 characters.'), 400
    if len(password) > 1024:
        return render_template('lender_setup.html', error='Password is too long.'), 400
    if password != confirmation:
        return render_template('lender_setup.html', error='The passwords do not match.'), 400
    with lock:
        if lender_auth_configured():
            return redirect(url_for('lender_login'))
        AUTH_FILE.write_text(json.dumps({'password_hash': generate_password_hash(password)}))
    session.clear()
    return redirect(url_for('lender_login'))


@app.get('/lender/login')
def lender_login():
    if not lender_auth_configured():
        if local_setup_allowed():
            return redirect(url_for('lender_setup'))
        return render_template(
            'lender_login.html',
            error='Lender access is not configured. Configure the lender password from the server terminal.',
            setup_required=True,
        ), 503
    if is_lender():
        return redirect(url_for('lender_page'))
    return render_template('lender_login.html')


@app.post('/lender/login')
def lender_login_submit():
    if not lender_auth_configured():
        if local_setup_allowed():
            abort(404)
        return render_template(
            'lender_login.html',
            error='Lender access is not configured. Configure the lender password from the server terminal.',
            setup_required=True,
        ), 503
    remote_addr = request.remote_addr or ''
    if login_is_limited(remote_addr):
        return render_template('lender_login.html', error='Too many attempts. Try again in 15 minutes.'), 429
    password_hash = lender_password_hash()
    if not check_password_hash(password_hash, request.form.get('password', '')):
        record_login_failure(remote_addr)
        return render_template('lender_login.html', error='Incorrect password.'), 401
    with login_attempt_lock:
        login_attempts.pop(remote_addr, None)
    session.clear()
    session['role'] = 'lender'
    session['csrf_token'] = secrets.token_urlsafe(32)
    session.permanent = True
    return redirect(url_for('lender_page'))


@app.post('/lender/logout')
def lender_logout():
    require_lender()
    session.clear()
    return redirect(url_for('lender_login'))


@app.get('/lender')
def lender_page():
    if not lender_auth_configured():
        if local_setup_allowed():
            return redirect(url_for('lender_setup'))
        return redirect(url_for('lender_login'))
    if not is_lender():
        return redirect(url_for('lender_login'))
    return render_template('lender.html')


@app.get('/uploads/<path:filename>')
def uploads(filename):
    app_id = Path(filename).name.partition('_')[0]
    if not ID_RE.fullmatch(app_id):
        abort(404)
    require_application_access(app_id)
    return send_from_directory(UPLOADS, filename)


@app.get('/api/events')
def events():
    role = session.get('role')
    app_id = session.get('application_id')
    if role not in ('lender', 'borrower') or (role == 'borrower' and not app_id):
        abort(401)
    q = queue.Queue()
    subscription = (q, role, app_id)
    with subscriber_lock:
        subscribers.add(subscription)

    def stream():
        try:
            yield 'retry: 2000\n\n'
            while True:
                try:
                    yield f'data: {json.dumps({"id": q.get(timeout=25)})}\n\n'
                except queue.Empty:
                    yield ': ping\n\n'
        finally:
            with subscriber_lock:
                subscribers.discard(subscription)

    return Response(stream(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@app.get('/api/applications')
def list_applications():
    require_lender()
    with lock:
        everyone = sorted(load().values(), key=lambda a: a.get('updatedAt', 0), reverse=True)
    return jsonify([view(a, everyone) for a in everyone])


@app.get('/api/applications/<app_id>')
def get_application(app_id):
    require_application_access(app_id)
    with lock:
        db = load()
    if app_id not in db:
        abort(404)
    return jsonify(view(db[app_id], list(db.values())))


@app.post('/api/apply/<app_id>')
def apply(app_id):
    require_borrower(app_id)
    if not ID_RE.match(app_id):
        abort(400)
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        abort(400)
    guarantors = clean_guarantors(body['guarantors']) if 'guarantors' in body else None
    with lock:
        db = load()
        cur = db.get(app_id) or {'id': app_id, 'createdAt': now(), 'status': 'draft'}
        for k in FIELDS:
            if k in body:
                cur[k] = body[k]
        if guarantors is not None:
            cur['guarantors'] = guarantors
        if body.get('status') in ('draft', 'submitted'):
            cur['status'] = body['status']
        cur['updatedAt'] = now()
        db[app_id] = cur
        save(db)
    notify(app_id)
    return jsonify(ok=True)


@app.post('/api/attachment/<app_id>/<kind>')
def attachment(app_id, kind):
    require_borrower(app_id)
    if not ID_RE.match(app_id) or kind not in ATTACHMENT_KINDS:
        abort(400)
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        abort(400)
    mimetype = upload.mimetype.lower()
    if mimetype not in ATTACHMENT_TYPES or (kind != 'lc1_letter' and mimetype not in IMAGE_TYPES):
        abort(400)
    data = upload.stream.read(MAX_ATTACHMENT_BYTES + 1)
    if not data or len(data) > MAX_ATTACHMENT_BYTES:
        abort(413 if len(data) > MAX_ATTACHMENT_BYTES else 400)
    extension, valid_signature = ATTACHMENT_TYPES[mimetype]
    if not valid_signature(data):
        abort(400)

    filename = f'{app_id}_{kind}.{extension}'
    with lock:
        db = load()
        application = db.get(app_id)
        if application is None:
            abort(404)
        attachments = application.setdefault('attachments', {})
        previous = attachments.get(kind, {}).get('filename')
        (UPLOADS / filename).write_bytes(data)
        attachments[kind] = {'filename': filename, 'mimetype': mimetype, 'uploadedAt': now()}
        application['updatedAt'] = now()
        save(db)
        allowed_old_names = {f'{app_id}_{kind}.{ext}' for ext, _ in ATTACHMENT_TYPES.values()}
        if previous in allowed_old_names and previous != filename:
            old_path = UPLOADS / previous
            if old_path.exists():
                old_path.unlink()
    notify(app_id)
    return jsonify(ok=True, filename=filename)


@app.post('/api/photo/<app_id>/<kind>')
def photo(app_id, kind):
    require_borrower(app_id)
    body = request.get_json(silent=True) or {}
    m = re.match(r'^data:image/jpeg;base64,(.+)$', body.get('data', ''))
    with lock:
        db = load()
        if not ID_RE.match(app_id) or app_id not in db or kind not in ('id', 'selfie') or not m:
            abort(400)
        (UPLOADS / f'{app_id}_{kind}.jpg').write_bytes(base64.b64decode(m.group(1)))
        db[app_id][kind + 'Ts'] = now()
        db[app_id][kind + 'Q'] = num(body.get('quality'))
        db[app_id]['updatedAt'] = now()
        save(db)
    notify(app_id)
    return jsonify(ok=True)


@app.post('/api/location/<app_id>')
def location(app_id):
    require_borrower(app_id)
    body = request.get_json(silent=True) or {}
    la, lo = body.get('la'), body.get('lo')
    if not isinstance(la, (int, float)) or not isinstance(lo, (int, float)):
        abort(400)
    with lock:
        db = load()
        a = db.get(app_id)
        if not a:
            abort(404)
        a['loc'] = {'la': la, 'lo': lo, 'ac': round(num(body.get('ac'))), 't': now()}
        trail = a.get('trail', [])
        if trail:
            dy = (trail[-1][0] - la) * 111320
            dx = (trail[-1][1] - lo) * 111320
            moved = (dx * dx * 0.99 + dy * dy) ** 0.5
        else:
            moved = 99
        if moved > 5:
            trail.append([la, lo])
        a['trail'] = trail[-60:]
        a['live'] = True
        a['updatedAt'] = now()
        save(db)
    notify(app_id)
    return jsonify(ok=True)


@app.post('/api/location/<app_id>/stop')
def location_stop(app_id):
    require_borrower(app_id)
    with lock:
        db = load()
        if app_id not in db:
            abort(404)
        db[app_id]['live'] = False
        db[app_id]['updatedAt'] = now()
        save(db)
    notify(app_id)
    return jsonify(ok=True)


@app.post('/api/decision/<app_id>')
def decision(app_id):
    require_lender()
    body = request.get_json(silent=True) or {}
    if body.get('status') not in ('approved', 'rejected', 'counter'):
        abort(400)
    with lock:
        db = load()
        if app_id not in db:
            abort(404)
        db[app_id].update(status=body['status'], note=str(body.get('note', ''))[:500],
                          decidedAt=now(), updatedAt=now())
        save(db)
    notify(app_id)
    return jsonify(ok=True)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        s.close()


def ensure_cert(ip):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    ensure_private_directory(CERT_DIR)
    ca_key_file = CERT_DIR / 'rootCA-key.pem'
    ca_pem_file = CERT_DIR / 'rootCA.pem'
    ca_der_file = CERT_DIR / 'rootCA.cer'
    cert_file, key_file = CERT_DIR / 'server.pem', CERT_DIR / 'server-key.pem'
    ip_file, ca_fingerprint_file = CERT_DIR / 'server.ip', CERT_DIR / 'server.ca'
    start = datetime.datetime.now(datetime.timezone.utc)

    if ca_key_file.exists() != ca_pem_file.exists():
        raise RuntimeError(f'Incomplete LoanBridge CA files in {CERT_DIR}')
    if ca_key_file.exists():
        ca_key = serialization.load_pem_private_key(ca_key_file.read_bytes(), password=None)
        ca_cert = x509.load_pem_x509_certificate(ca_pem_file.read_bytes())
        if (not isinstance(ca_key, rsa.RSAPrivateKey) or ca_key.key_size < 3072
                or ca_key.public_key().public_numbers() != ca_cert.public_key().public_numbers()
                or ca_cert.issuer != ca_cert.subject
                or not ca_cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca):
            raise RuntimeError(f'Invalid LoanBridge CA files in {CERT_DIR}')
        if not ca_der_file.exists():
            ca_der_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.DER))
    else:
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'LoanBridge Local CA')])
        ca_cert = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
                   .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(start - datetime.timedelta(days=1))
                   .not_valid_after(start + datetime.timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                                key_encipherment=False, data_encipherment=False,
                                                key_agreement=False, key_cert_sign=True, crl_sign=True,
                                                encipher_only=None, decipher_only=None), critical=True)
                   .sign(ca_key, hashes.SHA256()))
        ca_key_file.write_bytes(ca_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        ca_pem_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
        ca_der_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.DER))

    fingerprint = ca_cert.fingerprint(hashes.SHA1()).hex().upper()
    if os.name == 'nt':
        installed = subprocess.run(
            ['certutil.exe', '-user', '-store', 'Root', fingerprint],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        if installed.returncode != 0:
            subprocess.run(
                ['certutil.exe', '-user', '-addstore', '-f', 'Root', str(ca_der_file)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True)
    else:
        print(f'Trust the LoanBridge CA in your browser: {ca_pem_file}')

    if (cert_file.exists() and key_file.exists() and ip_file.exists()
            and ca_fingerprint_file.exists() and ip_file.read_text() == ip
            and ca_fingerprint_file.read_text() == fingerprint):
        cached_cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
        cached_key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
        if (cached_cert.issuer == ca_cert.subject
                and cached_cert.public_key().public_numbers() == cached_key.public_key().public_numbers()
                and cached_cert.not_valid_after_utc > start + datetime.timedelta(days=7)):
            return str(cert_file), str(key_file)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    san = x509.SubjectAlternativeName([
        x509.DNSName('localhost'),
        x509.IPAddress(ipaddress.ip_address('127.0.0.1')),
        x509.IPAddress(ipaddress.ip_address(ip)),
    ])
    cert = (x509.CertificateBuilder().subject_name(leaf_name).issuer_name(ca_cert.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start - datetime.timedelta(days=1))
            .not_valid_after(start + datetime.timedelta(days=90))
            .add_extension(san, critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                         key_encipherment=True, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=False, crl_sign=False,
                                         encipher_only=None, decipher_only=None), critical=True)
            .sign(ca_key, hashes.SHA256()))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    ip_file.write_text(ip)
    ca_fingerprint_file.write_text(fingerprint)
    return str(cert_file), str(key_file)


if __name__ == '__main__':
    if APP_ENV == 'production':
        raise SystemExit('Production mode must be served through the WSGI server; see DEPLOYMENT.md')
    ip = lan_ip()
    app.config['LAN_IP'] = ip
    cert, key = ensure_cert(ip)
    print(f'Lender (this PC):  https://127.0.0.1:{APP_PORT}/lender')
    if not lender_auth_configured():
        print(f'First-time lender password setup:  https://127.0.0.1:{APP_PORT}/lender/setup')
    borrower_origin = PUBLIC_URL or f'https://{ip}:{APP_PORT}'
    print(f'Borrower (phone):  {borrower_origin}/borrower')
    print(f'CA certificate (for trusted borrower devices):  {CERT_DIR / "rootCA.cer"}')
    app.run(host='0.0.0.0', port=APP_PORT, ssl_context=(cert, key), threaded=True, use_reloader=False)
