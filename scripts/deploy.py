import argparse
import getpass
import os
import secrets
import stat
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
PRIVATE = PROJECT / ".secrets"
COMPOSE = PROJECT / "django" / "compose.yml"
PROVIDERS = {"openai": "OpenAI", "deepseek": "DeepSeek"}


def save_secret(name, value, *, replace=False):
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    if stat.S_IMODE(PRIVATE.stat().st_mode) != 0o700 or PRIVATE.is_symlink():
        raise SystemExit(".secrets 必须是权限为 700 的目录")
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
    flags |= os.O_TRUNC if replace else os.O_EXCL
    fd = os.open(PRIVATE / name, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        os.fchmod(output.fileno(), 0o600)
        output.write(value)


def read_secret(name, *, required=True):
    path = PRIVATE / name
    if not path.exists():
        if required:
            raise SystemExit("请先运行 prepare_dev_db.py 准备部署密钥")
        return ""
    if path.is_symlink() or stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise SystemExit("密钥文件必须是权限为 600 的普通文件")
    return path.read_text(encoding="utf-8")


def verify_deepseek_key(key):
    if not key.isascii() or not key.isprintable() or " " in key:
        raise SystemExit("请输入 DeepSeek 平台生成的完整 API Key。")

    request = Request("https://api.deepseek.com/models")
    request.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise SystemExit("DeepSeek 认证检查未成功，请稍后重试。")
    except HTTPError as error:
        if error.code in (401, 403):
            raise SystemExit(
                f"DeepSeek 未接受此次输入的 API Key（HTTP {error.code}）。"
                "请在 DeepSeek 开放平台创建新密钥后重试。"
            ) from None
        raise SystemExit(
            f"DeepSeek 认证检查失败（HTTP {error.code}），请稍后重试。"
        ) from None
    except (URLError, TimeoutError):
        raise SystemExit(
            "暂时无法连接 DeepSeek 验证 API Key，请稍后重试。"
        ) from None


def compose_env():
    provider = read_secret("ai_provider", required=False).strip() or "openai"
    if provider not in PROVIDERS:
        raise SystemExit("AI 服务商配置无效")
    key = os.environ.get(f"{provider.upper()}_API_KEY") or read_secret(
        f"{provider}_api_key", required=False
    )
    token = read_secret("history_mcp_token", required=False)
    if not token:
        try:
            save_secret("history_mcp_token", secrets.token_urlsafe(32))
        except FileExistsError:
            pass
        token = read_secret("history_mcp_token")
    return {
        **os.environ,
        "DJANGO_DB_PASSWORD": read_secret("db_password"),
        "DJANGO_SECRET_KEY": read_secret("django_key"),
        # 空配置仍提供一个可挂载的密钥文件，Django 读取后识别为未配置。
        "ORDER_AI_PROVIDER": provider,
        "DJANGO_AI_API_KEY": key or "\n",
        "HISTORY_MCP_TOKEN": token,
    }


def workflow_users(command):
    for role in ("operator", "reviewer"):
        username = f"order-{role}"
        name = f"workflow_{role}_password"
        if not read_secret(name, required=False):
            try:
                save_secret(name, secrets.token_urlsafe(24))
            except FileExistsError:
                pass
        subprocess.run(
            [
                *command, "exec", "-T", "web", "python", "manage.py",
                "workflow_user", username, role, "--password-stdin",
            ],
            input=read_secret(name) + "\n", text=True, check=True,
        )
        print(f"{username} 的本机密码文件 {PRIVATE / name}")


def main():
    parser = argparse.ArgumentParser(description="管理本机 Django 订单工作台")
    parser.add_argument(
        "action",
        choices=[
            "up", "down", "status", "openai-key", "deepseek-key",
            "workflow-users",
        ],
    )
    args = parser.parse_args()
    if args.action.endswith("-key"):
        provider = args.action.removesuffix("-key")
        if not sys.stdin.isatty():
            raise SystemExit("请在终端交互输入 API Key")
        key = getpass.getpass(f"请输入 {PROVIDERS[provider]} API Key ").strip()
        if not key:
            raise SystemExit("未输入 API Key")
        if provider == "deepseek":
            verify_deepseek_key(key)
        save_secret(f"{provider}_api_key", key, replace=True)
        save_secret("ai_provider", provider, replace=True)
        print(f"已保存并选择 {PROVIDERS[provider]}。运行 deploy.py up 生效。")
        return
    command = ["docker", "compose", "-f", str(COMPOSE)]
    if args.action == "workflow-users":
        workflow_users(command)
        return
    if args.action == "up":
        environment = compose_env()
        subprocess.run(
            [*command, "build", "web", "nginx", "order-mcp"],
            env=environment,
            check=True,
        )
        subprocess.run(
            [
                *command,
                "up",
                "-d",
                "--no-build",
                "--force-recreate",
                "--wait",
                "--wait-timeout",
                "240",
            ],
            env=environment,
            check=True,
        )
    else:
        subprocess.run(
            [*command, "ps" if args.action == "status" else "down"], check=True
        )


if __name__ == "__main__":
    main()
