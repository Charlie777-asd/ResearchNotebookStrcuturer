"""
Production WSGI entry point for ResearchAI.

Run on Linux/macOS with Gunicorn (single worker + threads to keep in-memory
BoundedSessionStore consistent across requests):
    gunicorn -w 1 --threads 8 -b 0.0.0.0:5050 --timeout 180 wsgi:application

Run on Windows with Waitress:
    waitress-serve --host=127.0.0.1 --port=5050 --threads=8 wsgi:application
"""

import os
from werkzeug.middleware.proxy_fix import ProxyFix
from server import app as application

if os.environ.get("TRUST_PROXY", "false").lower() in ("1", "true", "yes"):
    application.wsgi_app = ProxyFix(application.wsgi_app, x_for=1, x_proto=1, x_host=1)

app = application

