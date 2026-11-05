"""本机启动。界面和接口在同一个进程里。不启停容器。"""

import os
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet

from netpulse.crypto import load_keys
from netpulse.db import make_engine
from netpulse.dm_dialect import DMDialect  # noqa: F401
from netpulse.host_lock import redis_client
from netpulse.httpapi import create_app
from netpulse.logsetup import configure_root, install_utc_time, uvicorn_log_config
from netpulse.stores import RedisNonce, default_replica_store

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
    # 2026-11-05 B0-1：Path.write_text 按 umask 落成 0664/0644，而这把密钥
    # 同时用于 Fernet 加密与会话签名。用 O_CREAT|O_TRUNC 显式给 0600，
    # 文件已存在时也再 chmod 一次（首次生成之外，重建/复制也可能放宽权限）。
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(key.decode("ascii"))
    os.chmod(path, 0o600)
    return key


def build():
    master = load_master()
    app = create_app(
        engine=make_engine(load_password()),
        # 2026-11-05 B2-1（H-09，违反 V7 §8.1）：`MemoryNonce` 只在进程内去重，
        # api 重启后 5 分钟窗口内的旧请求可以重放。换 `RedisNonce`（SET NX EX 600）。
        # **不要加「Redis 挂了就回退 MemoryNonce」**：那会重新打开重放窗口；
        # `httpapi` 的 StoreDown 处理器会把它转成 503「nonce store」。
        nonce=RedisNonce(redis_client(), ttl_sec=600),
        replicas=default_replica_store(),
        master_keys=load_keys(master.decode("ascii")),
        master_raw=master,
        static_dir=ROOT / "frontend" / "static",
    )
    return app


def main():
    # 日志时间统一 UTC + 给 root 装 handler（T6，2026-11-05）。
    # `install_utc_time()` 必须在 `uvicorn.run` 之前调：uvicorn 的 `dictConfig`
    # 在启动时按 `LOGGING_CONFIG` 建 formatter，类属性先设好才轮得到它继承。
    install_utc_time()
    configure_root()
    host = os.environ.get("NETPULSE_HOST", "127.0.0.1")
    port = int(os.environ.get("NETPULSE_PORT", "8080"))
    uvicorn.run(build(), host=host, port=port, log_config=uvicorn_log_config())


if __name__ == "__main__":
    main()
