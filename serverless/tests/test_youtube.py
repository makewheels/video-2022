import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from video_serverless.adapters.youtube import YoutubeHttpClient

CASES = json.loads((Path(__file__).parents[1] / "contracts/youtube/cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[f"{c['operation']}-{c['status']}" for c in CASES])
def test_hong_kong_contract(case):
    received = []

    class Stub(BaseHTTPRequestHandler):
        def handle_request(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            received.append((self.command, self.path, self.headers, data))
            self.send_response(case["status"])
            self.end_headers()
            self.wfile.write(case["body"].encode())

        do_GET = do_POST = handle_request

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Stub) as server:
        server.timeout = 2
        worker = Thread(target=server.handle_request)
        worker.start()
        try:
            client = YoutubeHttpClient(f"http://127.0.0.1:{server.server_port}/", timeout=2)
            method = getattr(client, case["operation"])
            argument = case["argument"]
            response = method() if argument is None else method(argument)
        finally:
            worker.join()

    [(verb, path, headers, data)] = received
    assert (verb, path) == (case["method"], case["path"])
    if verb == "POST":
        assert headers["X-Fc-Invocation-Type"] == "Async"
        assert headers["Content-Type"] == "application/json"
        assert json.loads(data) == argument
    else:
        assert headers["X-Fc-Invocation-Type"] is None
        assert data == b""
    assert response.status == case["status"]
    assert response.body == case["body"].encode()
