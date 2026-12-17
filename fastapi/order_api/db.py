from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from os import environ
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    require_tls: bool = False

    @classmethod
    def from_environment(cls) -> "Settings":
        password_file = environ.get("ORDER_DB_PASSWORD_FILE")
        if not password_file:
            raise RuntimeError("请设置 ORDER_DB_PASSWORD_FILE")
        try:
            password = Path(password_file).read_text(encoding="utf-8")
        except OSError:
            raise RuntimeError("无法读取 MySQL 密钥文件") from None
        return cls(
            host=environ.get("ORDER_DB_HOST", "192.168.0.110"),
            port=int(environ.get("ORDER_DB_PORT", "3306")),
            database=environ.get("ORDER_DB_NAME", "grundf"),
            user=environ.get("ORDER_DB_USER", "root"),
            password=password.removesuffix("\n").removesuffix("\r"),
        )


@contextmanager
def read_transaction(settings: Settings) -> Iterator[DictCursor]:
    connection = pymysql.connect(
        host=settings.host,
        port=settings.port,
        database=settings.database,
        user=settings.user,
        password=settings.password,
        charset="utf8mb4",
        connect_timeout=3,
        read_timeout=3,
        write_timeout=3,
        autocommit=True,
        cursorclass=DictCursor,
        ssl={"check_hostname": False} if settings.require_tls else None,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute("START TRANSACTION READ ONLY")
            yield cursor
    finally:
        # 关闭连接即结束只读事务。断开的连接不应覆盖原查询错误。
        with suppress(pymysql.Error):
            connection.close()
