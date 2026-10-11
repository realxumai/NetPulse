"""接口错误。status 是 HTTP 状态码。"""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class StoreDown(Exception):
    """防重放存储不可用。写请求应拒绝，而不是跳过 nonce 检查。"""
