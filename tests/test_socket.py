"""End-to-end socket test on localhost (no Mininet, no root). Run: python3 tests/test_socket.py"""
import csv
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app')
PORT = 18080


def wait_listening(port, timeout=5):
    end = time.time() + timeout
    while True:
        try:
            socket.create_connection(('127.0.0.1', port), timeout=0.5).close()
            return
        except OSError:
            if time.time() > end:
                raise
            time.sleep(0.05)


def ask(raw):
    with socket.create_connection(('127.0.0.1', PORT), timeout=5) as s:
        s.sendall(raw)
        return json.loads(s.makefile('rb').readline())


def test_server_and_client():
    srv = subprocess.Popen([sys.executable, os.path.join(APP, 'server.py'), '--name', 'srvT',
                            '--host', '127.0.0.1', '--port', str(PORT), '--report', 'none'],
                           stdout=subprocess.DEVNULL)
    try:
        wait_listening(PORT)
        out = os.path.join(tempfile.mkdtemp(), 'c.csv')
        subprocess.run([sys.executable, os.path.join(APP, 'client.py'), '--vip', '127.0.0.1',
                        '--port', str(PORT), '--threads', '4', '--duration', '2', '--work', '20',
                        '--out', out], check=True)
        with open(out, newline='') as f:
            rows = list(csv.DictReader(f))
        assert len(rows) > 20, len(rows)
        assert all(r['ok'] == '1' and r['server'] == 'srvT' for r in rows), rows[:3]

        assert ask(b'not json\n')['error'] == 'bad request'
        assert ask(b'{"id": 1, "size_kb": 10000000}\n')['error'] == 'bad request'   # would be ~10 GB
        assert ask(b'{"id": 2, "work_ms": -5}\n')['error'] == 'bad request'
        assert ask(b'[' * 60000 + b'\n')['error'] == 'bad request'   # too deep for the JSON parser
    finally:
        srv.kill()


if __name__ == '__main__':
    test_server_and_client()
    print('ok test_server_and_client')
