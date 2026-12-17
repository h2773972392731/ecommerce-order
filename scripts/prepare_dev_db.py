import ipaddress
import os
import re
import secrets
import shutil
import subprocess

from deploy import PRIVATE, PROJECT, read_secret, save_secret

TARGET = "192.168.0.110"
DATABASE = "ecommerce_order_dev"
ACCOUNT = "ecommerce_order_app"


def mysql_client():
    client = os.environ.get("ORDER_MYSQL_CLIENT") or shutil.which("mysql")
    if not client:
        local_client = PROJECT / ".local" / "mysql-client" / "bin" / "mysql"
        if local_client.is_file():
            client = str(local_client)
    if not client:
        raise SystemExit(
            "请安装 macOS MySQL 客户端，或设置 ORDER_MYSQL_CLIENT"
        )
    return client


def admin_query(sql):
    result = subprocess.run(
        [
            mysql_client(),
            "--no-defaults",
            "--login-path="
            + os.environ.get("ORDER_ADMIN_LOGIN_PATH", "giant-lan"),
            "--host=" + TARGET,
            "--port=3306",
            "--protocol=TCP",
            "--ssl-mode=REQUIRED",
            "--user=root",
            "--connect-timeout=5",
            "--batch",
            "--raw",
            "--skip-column-names",
        ],
        input=sql,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        code = re.search(r"ERROR ([0-9]+)", result.stderr)
        detail = f"（MySQL 错误 {code[1]}）" if code else ""
        # MySQL 的语法错误可能原样带出含凭据的 SQL。
        raise SystemExit("MySQL 管理命令失败" + detail)
    return result.stdout.strip()


def main():
    origin, database_exists, account_exists = admin_query(
        "SELECT SUBSTRING_INDEX(USER(), '@', -1), "
        f"EXISTS(SELECT 1 FROM information_schema.SCHEMATA "
        f"WHERE SCHEMA_NAME = '{DATABASE}'), "
        f"EXISTS(SELECT 1 FROM mysql.user WHERE User = '{ACCOUNT}');"
    ).split("\t")
    host = str(ipaddress.IPv4Address(origin))
    marker = PRIVATE / "db_client_host"
    if marker.exists():
        if read_secret("db_client_host") != host:
            raise SystemExit(
                "Docker 的 MySQL 来源地址已变化，请核实开发库账号授权"
            )
    elif database_exists == "1" or account_exists == "1":
        raise SystemExit("开发库或应用账户已存在，请核实归属后再初始化")
    else:
        if not (PRIVATE / "db_password").exists():
            save_secret("db_password", secrets.token_urlsafe(36))
        if not (PRIVATE / "django_key").exists():
            save_secret("django_key", secrets.token_urlsafe(48))
        save_secret("db_client_host", host)
    password = read_secret("db_password")
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,100}", password):
        raise SystemExit("开发库密钥文件格式无效")
    user = f"'{ACCOUNT}'@'{host}'"
    commands = []
    if database_exists == "0":
        commands.append(
            f"CREATE DATABASE `{DATABASE}` CHARACTER SET utf8mb4 "
            "COLLATE utf8mb4_0900_ai_ci;"
        )
    if account_exists == "0":
        commands.append(
            f"CREATE USER {user} IDENTIFIED BY '{password}' REQUIRE SSL;"
        )
    commands.append(
        "GRANT SELECT, INSERT, UPDATE, CREATE, ALTER, INDEX, REFERENCES "
        f"ON `{DATABASE}`.* TO {user};"
    )
    admin_query("\n".join(commands))
    print(f"开发库 {DATABASE} 和专用应用账户已就绪")


if __name__ == "__main__":
    main()
