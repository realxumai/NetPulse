"""停摆演练用的本机 Webhook 接收端（2026-10-30，V7 §27.6）。

只做一件事：把收到的每个 POST **原样**（含头与 body 字节）追加一行 JSON 到文件，
供事后核对「摘要真的发出去了、发的是哪一类事件、签名对不对」。
**不验签、不解析**——这是一个录音机，判据在演练脚本里。

跑法：
    backend/.venv/bin/python test/2026-10-30-soak/sink.py /tmp/sink.jsonl 18080
"""

import json
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT = sys.argv[1]
PORT = int(sys.argv[2])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        record = {
            "received_at": datetime.now(timezone.utc).isoformat(),
            "path": self.path,
            "headers": dict(self.headers),
            "body": body.decode("utf-8", "replace"),
        }
        with open(OUT, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
