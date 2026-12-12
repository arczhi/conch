"""Smallest possible OpenAI-compatible mock: turn 1 returns a bash action, turn 2 says DONE.
It lets CI exercise the whole agent loop without an API key."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

REPLIES = [
    "write the file first:\n```bash\necho hi > out.txt\ncat out.txt\n```",
    "DONE",
]
calls = 0


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        global calls
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = {
            "choices": [{"message": {"role": "assistant", "content": REPLIES[min(calls, 1)]}}],
            "usage": {"total_tokens": 42},
        }
        calls += 1
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
