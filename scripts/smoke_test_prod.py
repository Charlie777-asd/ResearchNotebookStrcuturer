"""Post-deployment production smoke test for STRUCTURA (backend & optional separate frontend origin)."""
import sys
import urllib.error
import urllib.request
import json


def check(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=90) as resp:
        return resp.status, resp.headers, resp.read()


def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/smoke_test_prod.py <BACKEND_URL> [FRONTEND_URL]")
        sys.exit(2)
    backend = sys.argv[1].rstrip("/")
    frontend = sys.argv[2].rstrip("/") if len(sys.argv) > 2 else backend

    st, hdrs, body = check(f"{backend}/api/health", headers={"Origin": frontend})
    health = json.loads(body.decode("utf-8"))
    assert st == 200 and health.get("status") == "ok", health
    print(f"[OK] Health: engine={health.get('engine')} semantic={health.get('capabilities', {}).get('active')}")
    if frontend != backend:
        acao = hdrs.get("Access-Control-Allow-Origin", "")
        assert acao == frontend, f"CORS mismatch: got {acao!r}, expected {frontend!r}"
        print(f"[OK] CORS Access-Control-Allow-Origin={acao}")

    for path in ("/", "/workspace"):
        try:
            st_f, _, body_f = check(f"{frontend}{path}")
        except urllib.error.HTTPError as exc:
            if path == "/workspace" and exc.code == 404:
                st_f, _, body_f = check(f"{frontend}/workspace.html")
            else:
                raise
        txt = body_f.decode("utf-8", errors="ignore")
        assert st_f == 200 and "STRUCTURA" in txt, (path, st_f)
        if frontend != backend:
            assert f'<meta name="research-api-origin" content="{backend}">' in txt, "Incorrect frontend API origin"
        print(f"[OK] Frontend {path}: HTTP {st_f}, {len(body_f)} bytes")

    st_t, _, body_t = check(f"{backend}/api/templates")
    tpls = json.loads(body_t.decode("utf-8")).get("templates", [])
    assert st_t == 200 and len(tpls) >= 8, len(tpls)
    print(f"[OK] Templates: {len(tpls)} loaded")
    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
