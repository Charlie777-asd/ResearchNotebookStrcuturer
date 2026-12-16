"""Optional private feedback, independent of research processing."""
from collections import defaultdict, deque
from http.client import HTTPSConnection, HTTPException
import json
import logging
from observability import event
import os
import re
from threading import Lock
from time import monotonic
from uuid import UUID

from flask import Blueprint, jsonify, request

pulse_api = Blueprint('pulse', __name__, url_prefix='/api/pulse')
_attempts = defaultdict(deque)
_lock = Lock()


def _settings():
    url = os.environ.get('STRUCTURA_PULSE_URL', '').rstrip('/')
    key = os.environ.get('STRUCTURA_PULSE_SERVICE_ROLE_KEY', '').strip()
    if (os.environ.get('STRUCTURA_PULSE_ENABLED') == '1'
            and re.fullmatch(r'https://[a-z0-9-]{8,64}\.supabase\.co', url)
            and key.startswith(('eyJ', 'sb_secret_'))):
        return url.removeprefix('https://'), key


def feedback_configured():
    return bool(_settings())


@pulse_api.get('/config')
def config():
    response = jsonify(enabled=feedback_configured())
    response.headers['Cache-Control'] = 'no-store'
    return response


def _allow(address):
    now = monotonic()
    with _lock:
        for ip in list(_attempts):
            queue = _attempts[ip]
            while queue and now - queue[0] >= 60:
                queue.popleft()
            if not queue:
                del _attempts[ip]
        if len(_attempts) >= 10000 or len(_attempts[address]) >= 5:
            return False
        _attempts[address].append(now)
        return True


def _insert(host, key, name, rating, comment):
    headers = {'apikey': key, 'Content-Type': 'application/json'}
    if key.startswith('eyJ'):
        headers['Authorization'] = 'Bearer ' + key
    db = HTTPSConnection(host, timeout=8)
    try:
        db.request('POST', '/rest/v1/rpc/structura_pulse_private_submit',
                   json.dumps(dict(p_name=name, p_rating=rating, p_comment=comment)), headers)
        response = db.getresponse()
        event("supabase.response", status=response.status,
              level=logging.INFO if response.status == 200 else logging.ERROR)
        if response.status != 200:
            raise HTTPException('Insert failed')
        value = json.loads(response.read(256))
        # The RPC returns null only for a recent duplicate, otherwise the inserted UUID.
        return None if value is None else str(UUID(str(value)))
    finally:
        db.close()


@pulse_api.post('/feedback')
def feedback():
    if request.content_length is None or request.content_length > 24576:
        return jsonify(error='Feedback is too large.'), 413
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {'name', 'rating', 'comment'}:
        return jsonify(error='Enter a name, a rating and a comment.'), 400
    name, rating, comment = data['name'], data['rating'], data['comment']
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 48
            or not isinstance(comment, str) or not 10 <= len(comment.strip()) <= 2000
            or type(rating) is not int or not 1 <= rating <= 5
            or '\\x00' in name + comment):
        return jsonify(error='Use 1–48 characters for your name, 1–5 stars and 10–2000 characters for comments.'), 400
    settings = _settings()
    if not settings:
        event("supabase.disabled", level=logging.WARNING)
        return jsonify(error='Feedback is not configured yet. Your comment has not been sent.'), 503
    if not _allow(request.remote_addr):
        return jsonify(error='Too many submissions. Please wait a minute.'), 429
    try:
        entry = _insert(*settings, name.strip(), rating, comment.strip())
    except (OSError, HTTPException, ValueError):
        event("supabase.failed", level=logging.ERROR, exc=True)
        return jsonify(error='Feedback could not be confirmed. Please try again later.'), 502
    if not entry:
        return jsonify(error='This feedback was already received.'), 409
    return jsonify(id=entry), 201
