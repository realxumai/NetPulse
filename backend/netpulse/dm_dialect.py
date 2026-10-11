"""连接达梦用的 SQLAlchemy 方言。模型仍用通用类型，不在这里改列类型。"""

from sqlalchemy.dialects import registry
from sqlalchemy.engine.default import DefaultDialect, DefaultExecutionContext
from sqlalchemy.sql import sqltypes
from sqlalchemy.types import Boolean, DateTime


class DMBoolean(Boolean):
    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            return 1 if value else 0

        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None:
                return None
            return bool(value)

        return process


class DMDateTime(DateTime):
    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            tz = getattr(value, "tzinfo", None)
            if tz is not None:
                from datetime import timezone

                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            return value

        return process


class DMExecutionContext(DefaultExecutionContext):
    def get_lastrowid(self):
        # 驱动自己的 lastrowid 不是 IDENTITY。插入后在同一连接上读 @@IDENTITY。
        cursor = self.connection.connection.cursor()
        try:
            cursor.execute("SELECT @@IDENTITY")
            row = cursor.fetchone()
        finally:
            cursor.close()
        return int(row[0])


class DMDialect(DefaultDialect):
    name = "dm"
    driver = "dmPython"
    supports_statement_cache = True
    supports_native_boolean = False
    supports_sane_rowcount = True
    implicit_returning = False
    postfetch_lastrowid = True
    execution_ctx_cls = DMExecutionContext
    max_identifier_length = 128
    colspecs = {sqltypes.Boolean: DMBoolean, sqltypes.DateTime: DMDateTime}

    @classmethod
    def import_dbapi(cls):
        from netpulse.dm_client import prepare

        prepare()
        return __import__("dmPython")

    def create_connect_args(self, url):
        opts = url.translate_connect_args(username="user")
        port = int(opts.pop("port") or 5236)
        host = opts.pop("host")
        return [], {
            "user": opts.pop("user"),
            "password": opts.pop("password") or "",
            "server": host,
            "port": port,
        }

    def get_default_isolation_level(self, dbapi_conn):
        return "READ COMMITTED"

    def on_connect(self):
        def disable_autocommit(dbapi_conn):
            # 默认 autoCommit=1 时，失败的下一条语句留不住上一条插入。
            dbapi_conn.autoCommit = 0

        return disable_autocommit

    def do_rollback(self, dbapi_connection):
        dbapi_connection.rollback()

    def do_commit(self, dbapi_connection):
        dbapi_connection.commit()


registry.register("dm.dmPython", "netpulse.dm_dialect", "DMDialect")
