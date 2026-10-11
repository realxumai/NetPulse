"""本机启动。界面和接口在同一个进程里。不启停容器。"""

import os
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401
from netpulse.httpapi import create_app
from netpulse.stores import FileReplicaStore, MemoryNonce

ROOT = Path(__file__).resolve().parents[2]


def load_password() -> str:
    env = os.environ.get("NETPULSE_PASSWORD")
    if env:
        return env.strip()
    return (ROOT / "dm8" / "netpulse.pwd").read_text(encoding="utf-8").strip()


def load_master() -> bytes:
    env = os.environ.get("APP_MASTER_KEY")
    if env:
        return env.strip().encode("ascii")
    path = ROOT / "backend" / ".runtime" / "master.key"
    if path.is_file():
        return path.read_text(encoding="ascii").strip().encode("ascii")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_text(key.decode("ascii"), encoding="ascii")
    return key


def build():
    master = load_master()
    runtime = ROOT / "backend" / ".runtime" / "collect_replicas.json"
    app = create_app(
        engine=make_engine(load_password()),
        nonce=MemoryNonce(),
        replicas=FileReplicaStore(runtime),
        master_keys=load_keys(master.decode("ascii")),
        master_raw=master,
        static_dir=ROOT / "frontend" / "static",
    )
    return app


def main():
    host = os.environ.get("NETPULSE_HOST", "127.0.0.1")
    port = int(os.environ.get("NETPULSE_PORT", "8080"))
    uvicorn.run(build(), host=host, port=port)


if __name__ == "__main__":
    main()
