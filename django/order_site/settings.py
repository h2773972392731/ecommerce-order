from os import environ
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def read_secret(name, *, required=True):
    file_name = environ.get(f"{name}_FILE")
    value = (
        Path(file_name).read_text(encoding="utf-8").rstrip("\r\n")
        if file_name
        else environ.get(name, "")
    )
    if required and not value:
        raise ImproperlyConfigured(f"{name} 未配置")
    return value


SECRET_KEY = read_secret("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
ROOT_URLCONF = "order_site.urls"
WSGI_APPLICATION = "order_site.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "orders",
]
MIDDLEWARE = [
    "order_site.middleware.request_log",
    "order_site.middleware.DatabaseFailureMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request"
            ],
        },
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "HOST": environ.get("DJANGO_DB_HOST", "192.168.0.110"),
        "PORT": environ.get("DJANGO_DB_PORT", "3306"),
        "NAME": environ.get("DJANGO_DB_NAME", "ecommerce_order_dev"),
        "USER": environ.get("DJANGO_DB_USER", "ecommerce_order_app"),
        "PASSWORD": read_secret("DJANGO_DB_PASSWORD"),
        "OPTIONS": {
            "charset": "utf8mb4",
            "isolation_level": "read committed",
            "ssl_mode": "REQUIRED",
            "connect_timeout": 4,
            "read_timeout": int(environ.get("DJANGO_DB_READ_TIMEOUT", "5")),
            "write_timeout": 5,
        },
        "CONN_HEALTH_CHECKS": True,
    }
}
WORKFLOW_TEST_DATABASE = bool(environ.get("DJANGO_TEST_DB_NAME"))
if WORKFLOW_TEST_DATABASE:
    test_db = DATABASES["default"]
    if (
        environ["DJANGO_TEST_DB_NAME"] != "ecommerce_django_test"
        or test_db["NAME"] != "ecommerce_django_test"
        or test_db["USER"] != "ecommerce_django_test_user"
        or test_db["HOST"] != "192.168.0.110"
    ):
        raise ImproperlyConfigured("集成测试只能使用专用远端测试库和账号")
    test_db["TEST"] = {"NAME": "ecommerce_django_test"}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_TZ = True
SECURE_REFERRER_POLICY = "same-origin"
LEGACY_API_BASE_URL = environ.get("LEGACY_API_BASE_URL", "http://api:8000")
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_AGE = 8 * 60 * 60
LOGIN_URL = "workflow_login"
LOGIN_REDIRECT_URL = "workflow_list"
LOGOUT_REDIRECT_URL = "workflow_login"
HISTORY_MCP_URL = environ.get("HISTORY_MCP_URL", "")
HISTORY_MCP_TOKEN = read_secret("HISTORY_MCP_TOKEN", required=False)
ORDER_AI_WORKFLOW_V2 = environ.get("ORDER_AI_WORKFLOW_V2") == "1"
AI_PROVIDER = environ.get("AI_PROVIDER", "openai")
if AI_PROVIDER == "openai":
    AI_PROVIDER_NAME = "OpenAI"
    AI_BASE_URL = environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    AI_MODEL = environ.get("OPENAI_MODEL", "gpt-5.4-mini")
elif AI_PROVIDER == "deepseek":
    AI_PROVIDER_NAME = "DeepSeek"
    AI_BASE_URL = "https://api.deepseek.com"
    AI_MODEL = environ.get("DEEPSEEK_MODEL", "deepseek-flash")
else:
    raise ImproperlyConfigured("AI_PROVIDER 必须为 openai 或 deepseek")
AI_API_KEY = read_secret("DJANGO_AI_API_KEY", required=False)
if AI_PROVIDER == "openai" and not AI_API_KEY:
    AI_API_KEY = read_secret("DJANGO_OPENAI_API_KEY", required=False)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
        },
    },
    "loggers": {
        "orders": {
            "handlers": ["stdout"],
            "level": "INFO",
            "propagate": False,
        },
    },
}
