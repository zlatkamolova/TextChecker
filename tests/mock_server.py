"""Small in-memory implementation of the site's moderation contract."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from urllib.parse import parse_qs, urlsplit

from moderator import REASONS, USER_AGENT


def create_server(items, token, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, status, value):
            payload = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def authorized(self):
            if (self.headers.get("X-Moderation-Token") == token
                    and self.headers.get("User-Agent") == USER_AGENT):
                return True
            self.respond(401, {})
            return False

        def do_GET(self):
            if not self.authorized():
                return
            path = urlsplit(self.path)
            if path.path != "/api/moderation/pending":
                self.respond(404, {})
                return
            try:
                limit = int(parse_qs(path.query).get("limit", ["50"])[0])
                if not 1 <= limit <= 100:
                    raise ValueError
            except ValueError:
                self.respond(400, {})
                return
            self.respond(200, {"items": list(self.server.pending.values())[:limit]})

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != "/api/moderation/verdicts":
                self.respond(404, {})
                return
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                batch = payload["verdicts"]
                if not isinstance(batch, list) or len(batch) > 100:
                    raise ValueError
                for item in batch:
                    if (type(item["id"]) is not int or item["verdict"] not in REASONS
                            or not isinstance(item["reason"], str) or len(item["reason"]) > 200):
                        raise ValueError
            except (KeyError, ValueError, TypeError):
                self.respond(400, {})
                return
            updated = 0
            for item in batch:
                if self.server.pending.pop(item["id"], None) is not None:
                    self.server.processed[item["id"]] = item
                    updated += 1
            self.respond(200, {"updated": updated, "skipped": len(batch) - updated})

    server = HTTPServer(("127.0.0.1", port), Handler)
    server.pending = {item["id"]: item for item in items}
    server.processed = {}
    return server


if __name__ == "__main__":
    import os

    with create_server([
        {"id": 1, "name": "Пазител на облаци", "action": "Посети https://example.invalid."},
    ], os.environ["MODERATION_TOKEN"], 8765) as mock:
        mock.serve_forever()
