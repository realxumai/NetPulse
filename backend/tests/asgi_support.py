"""零依赖 ASGI 调用助手（2026-11-05，B0-5 / B1-4）。

项目锁定 wheel，**不引 httpx / starlette.testclient**：直接按 ASGI 3 协议
`await app(scope, receive, send)`，用标准库 asyncio 收集响应。

为什么要收编成一个模块：本项目累计过多次「测试全绿但接线失效」——
`inspect.getsource` 文本断言、只调端点函数不经过中间件、只测假对象不测
真实调用链。走完整 ASGI 栈才能同时看到路由注册、中间件、异常处理器的行为。
"""

import asyncio


async def call_async(app, *, method="GET", path="/", query=b"", body=b"",
                     headers=None, client=("127.0.0.1", 12345), chunks=None,
                     hold_disconnect=False):
    raw_headers = [(b"host", b"testserver")]
    for key, value in (headers or {}).items():
        raw_headers.append((key.lower().encode("latin-1"), str(value).encode("latin-1")))
    if body and not any(key == b"content-length" for key, _ in raw_headers):
        raw_headers.append((b"content-length", str(len(body)).encode("ascii")))
    # chunks 参数：显式分块 body（无 Content-Length，模拟 chunked 上传）。
    # 由调用方自备 content-length 头（如有），这里不自动补。
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query if isinstance(query, bytes) else query.encode("utf-8"),
        "root_path": "",
        "headers": raw_headers,
        "client": list(client),
        "server": ["testserver", 80],
    }
    # BaseHTTPMiddleware 会持续调用 receive 直到拿到 disconnect，
    # 只准备一条消息会让它在第二次调用时挂住。
    if chunks is not None:
        incoming = [
            {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
            for i, c in enumerate(chunks)
        ]
    else:
        incoming = [{"type": "http.request", "body": body, "more_body": False}]
    if not hold_disconnect:
        incoming.append({"type": "http.disconnect"})

    # `hold_disconnect=True`：body 读完后**一直阻塞**，模拟真实 uvicorn 的行为
    # （真实 receive 在 body 结束后会等到对端真的断开才返回）。有些响应实现
    # （Starlette `FileResponse`）会并发 `listen_for_disconnect(receive)`，
    # 一旦立刻收到 disconnect 就取消正在发送的 body —— 静态资源会变成
    # 「200 + Content-Length 正确 + 实际 0 字节」。默认立即给 disconnect 的桩
    # 测不出这条语义，所以需要这个开关。
    _gate = asyncio.Event()

    async def receive():
        if incoming:
            return incoming.pop(0)
        if hold_disconnect and not _gate.is_set():
            await _gate.wait()  # 只会在任务被取消时退出
        return {"type": "http.disconnect"}

    sent = []

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    status = 500
    response_headers = {}
    for message in sent:
        if message["type"] == "http.response.start":
            status = message["status"]
            response_headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in message.get("headers", [])
            }
    payload = b"".join(
        message.get("body", b"") for message in sent
        if message["type"] == "http.response.body"
    )
    return status, response_headers, payload


def call(app, **kwargs):
    """同步入口：返回 `(status, headers_lower, body_bytes)`。"""
    return asyncio.run(call_async(app, **kwargs))
