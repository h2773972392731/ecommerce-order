from os import environ

# 合成评测只加载模型配置和 Django 模型定义。
SECRET_KEY = "local-synthetic-evaluation"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "orders",
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
AI_PROVIDER = environ.get("ORDER_AI_PROVIDER", "deepseek")
AI_API_KEY = environ.get("WORKFLOW_EVAL_MODEL_KEY", "")
AI_BASE_URL = (
    "https://api.deepseek.com"
    if AI_PROVIDER == "deepseek"
    else "https://api.openai.com/v1"
)
AI_MODEL = (
    environ.get("DEEPSEEK_MODEL", "deepseek-flash")
    if AI_PROVIDER == "deepseek"
    else environ.get("OPENAI_MODEL", "gpt-5.4-mini")
)
