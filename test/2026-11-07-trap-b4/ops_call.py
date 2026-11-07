"""外部接口的 HMAC 调用器（B4 走查用）。

为什么需要它：`/api/v1/external/ops/*` 三个端点都要求
`Authorization: Bearer <token>` + `X-Timestamp` / `X-Nonce` / `X-Signature`，
签名覆盖 `方法\\n路径\\n时间戳\\nnonce\\n` + 原始 body（`netpulse/sign.py`）。
拿 curl 直接打只能测到 `401 bearer`，测不到 scope 与业务分支。

Token 与密钥都**不进代码**：
- 明文 token 从 `backend/.runtime/ops-check-tokens.txt` 读（0600，签发时就写在那儿）；
- `hmac_secret` 由库里 `api_tokens` 行的密文用 `APP_MASTER_KEY` 解出来，
  与 API 进程同一套（`netpulse.crypto.decrypt`）。

用法（在 `backend/` 下跑，或先 `cd backend`）：

    NETPULSE_PASSWORD="$(cat ../dm8/netpulse.pwd)" .venv/bin/python \\
        ../test/2026-11-07-trap-b4/ops_call.py which=full \\
        path=/api/v1/external/ops/trap-target:dry-run \\
        body='{"switch_ids":[3172]}'

`which=noscope` 用来取那个**没有** `ops:trap-target` 的 token——判据是 `403`，
用来证明 scope 真的卡住了，而不是「谁都能打」。
"""

import json
import os
import secrets
import sys
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from netpulse.auth import token_hash  # noqa: E402
from netpulse.crypto import decrypt  # noqa: E402
from netpulse.db import make_engine  # noqa: E402
from netpulse.main import load_keys, load_master, load_password  # noqa: E402
from netpulse.models import ApiToken  # noqa: E402
from netpulse.sign import sign  # noqa: E402

TOKENS = os.path.join(os.path.dirname(__file__), "..", "..", "backend", ".runtime",
                      "ops-check-tokens.txt")
BASE = os.environ.get("NETPULSE_BASE", "http://127.0.0.1:8080")


def read_tokens() -> dict:
    out = {}
    with open(TOKENS, encoding="utf-8") as handle:
        for line in handle:
            if "=" in line:
                key, value = line.strip().split("=", 1)
                out[key] = value
    return out


def hmac_secret_for(raw_token: str) -> bytes:
    engine = make_engine(load_password())
    keys = load_keys(load_master().decode("ascii"))
    with Session(engine) as session:
        row = session.scalars(
            select(ApiToken).where(ApiToken.token_hash == token_hash(raw_token))).one()
        secret = decrypt(keys, row.hmac_secret_encrypted).encode("utf-8")
    engine.dispose()
    return secret


def call(which: str, path: str, body: dict) -> tuple[int, dict]:
    tokens = read_tokens()
    raw_token = tokens[which]
    secret = hmac_secret_for(raw_token)
    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stamp = str(int(time.time()))
    nonce = secrets.token_hex(12)
    signature = sign(secret, "POST", path, stamp, nonce, payload)
    request = urllib.request.Request(
        BASE + path, data=payload, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {raw_token}",
                 "X-Timestamp": stamp, "X-Nonce": nonce, "X-Signature": signature})
    try:
        with urllib.request.urlopen(request, timeout=180) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def main() -> int:
    args = dict(part.split("=", 1) for part in sys.argv[1:] if "=" in part)
    which = args.get("which", "full")
    path = args.get("path")
    if not path:
        print("必须给 path=/api/v1/...", file=sys.stderr)
        return 2
    body = json.loads(args.get("body", "{}"))
    status, data = call(which, path, body)
    print(f"HTTP {status}")
    print(json.dumps(data, ensure_ascii=False, indent=2)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
