"""接口错误。status 是 HTTP 状态码。"""


class ApiError(Exception):
    def __init__(self, status: int, message: str, data: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        # 例如档案被引用时的 switch_id 清单。只放定位信息，不放凭证。
        self.data = data or {}


class StoreDown(Exception):
    """防重放存储不可用。写请求应拒绝，而不是跳过 nonce 检查。"""
