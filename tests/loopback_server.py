"""Local Chromium fixture. EOF from the parent lets Python clean its private temp directories."""
import logging
from pathlib import Path
import sys
import threading
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import app, PARSE_JOBS

if __name__ == "__main__":
    logging.getLogger("werkzeug").disabled = True
    with make_server("127.0.0.1", int(sys.argv[1]), app, threaded=True) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            sys.stdin.read()
        finally:
            server.shutdown()
            with PARSE_JOBS.lock:
                PARSE_JOBS._close_worker()
