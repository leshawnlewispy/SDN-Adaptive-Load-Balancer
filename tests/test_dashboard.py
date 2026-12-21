"""The dashboard runs as root, so only its own page may drive it. Run: python3 tests/test_dashboard.py"""
import http.client
import importlib.util
import os
import threading
from http.server import ThreadingHTTPServer

spec = importlib.util.spec_from_file_location(
    'dashboard_server', os.path.join(os.path.dirname(__file__), '..', 'dashboard', 'server.py'))
dash = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dash)

GOOD = {'Host': 'localhost:8000', 'Origin': 'http://localhost:8000', 'Content-Type': 'application/json'}


def call(method, path, headers, body=None):
    srv = ThreadingHTTPServer(('127.0.0.1', 0), dash.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
        c.request(method, path, body=body, headers=headers)   # our Host header replaces the real one
        return c.getresponse().status
    finally:
        srv.shutdown()


def test_rejects_cross_site_and_rebinding():
    assert call('GET', '/api/status', {'Host': 'evil.example:8000'}) == 403              # DNS rebinding
    assert call('POST', '/api/run', {**GOOD, 'Content-Type': 'text/plain'}, '{}') == 403  # simple cross-site form
    assert call('POST', '/api/run', {**GOOD, 'Origin': 'http://evil.example'}, '{}') == 403


def test_allows_own_page():
    assert call('GET', '/api/status', {'Host': 'localhost:8000'}) == 200
    # passes the guard, then input validation rejects it, so nothing is started
    assert call('POST', '/api/run', GOOD, '{"scenario": "E9"}') == 400


def test_rejects_bad_bodies():
    assert call('POST', '/api/run', {**GOOD, 'Content-Length': '999999999'}, '{}') == 413  # never read
    assert call('POST', '/api/run', {**GOOD, 'Content-Length': '-1'}, '{}') == 413
    assert call('POST', '/api/run', {**GOOD, 'Content-Length': 'abc'}, '{}') == 413
    assert call('POST', '/api/run', GOOD, '[1, 2]') == 400       # JSON, but not an object


def test_p95_matches_pandas_linear():
    assert dash.p95([10, 20]) == 19.5
    assert dash.p95([7]) == 7
    assert dash.p95([]) is None


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok', name)
