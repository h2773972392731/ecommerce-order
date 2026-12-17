import ipaddress
import re
import secrets

from deploy import PRIVATE, read_secret, save_secret
from prepare_dev_db import admin_query


TEST_DATABASES = {
    "fastapi": (
        "ecommerce_fastapi_test",
        "SELECT, INSERT, UPDATE, CREATE, DROP",
    ),
    "django": (
        "ecommerce_django_test",
        "SELECT, INSERT, UPDATE, DELETE, CREATE, "
        "ALTER, INDEX, REFERENCES, DROP",
    ),
}


def prepare(name, database, privileges):
    account = f"{database}_user"
    result = admin_query(
        "SELECT SUBSTRING_INDEX(USER(), '@', -1), "
        "EXISTS(SELECT 1 FROM information_schema.SCHEMATA "
        f"WHERE SCHEMA_NAME = '{database}'), "
        f"EXISTS(SELECT 1 FROM mysql.user WHERE User = '{account}'), "
        f"EXISTS(SELECT 1 FROM mysql.user WHERE User = '{account}' "
        "AND Host = SUBSTRING_INDEX(USER(), '@', -1)), "
        "@@GLOBAL.partial_revokes;"
    )
    flags = result.split("\t")
    origin, has_db, has_user, has_local_user, literal_grants = flags
    host = str(ipaddress.IPv4Address(origin))
    marker = f"{name}_test_db_host"
    password_file = f"{name}_test_db_password"
    if (PRIVATE / marker).exists():
        if read_secret(marker) != host:
            raise SystemExit(f"{name} 测试库的客户端地址已变化，请核实授权")
        if has_user == "1" and has_local_user == "0":
            raise SystemExit(f"{name} 测试账号的授权地址与本机不一致")
    else:
        if has_db == "1" or has_user == "1":
            raise SystemExit(f"{name} 测试库或账号已存在，请核实归属")
        if not (PRIVATE / password_file).exists():
            save_secret(password_file, secrets.token_urlsafe(36))
        save_secret(marker, host)

    password = read_secret(password_file)
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", password):
        raise SystemExit(f"{name} 测试库密钥文件格式无效")
    user = f"'{account}'@'{host}'"
    commands = []
    if has_db == "0":
        commands.append(
            f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 "
            "COLLATE utf8mb4_0900_ai_ci;"
        )
    if has_local_user == "0":
        commands.append(
            f"CREATE USER {user} IDENTIFIED BY '{password}' REQUIRE SSL;"
        )
    # 关闭 partial_revokes 时，库级授权中的下划线需要按字面转义。
    grant_db = (
        database.replace("_", r"\_") if literal_grants == "0" else database
    )
    commands.append(f"GRANT {privileges} ON `{grant_db}`.* TO {user};")
    admin_query("\n".join(commands))
    print(f"测试库 {database} 和专用账号已就绪")


if __name__ == "__main__":
    for suite, (schema, grants) in TEST_DATABASES.items():
        prepare(suite, schema, grants)
