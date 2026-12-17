# 电商订单系统

FastAPI 提供历史订单查询与汇总接口。Django 提供订单工作台、AI 查单和订单异常处理，经 Gunicorn 和 Nginx 发布到本机。

| 目录 | 用途 | 本机入口 |
| --- | --- | --- |
| [fastapi/](fastapi/README.md) | 历史订单与商品 API、测试和 Docker 配置 | [Swagger](http://127.0.0.1:8000/docs) |
| [django/](django/README.md) | 订单后台、商品查询、AI 查单、测试和 Docker 配置 | [订单工作台](http://127.0.0.1:8080/) · [商品查询](http://127.0.0.1:8080/products/) |
| `scripts/` | 数据库初始化、集成测试和 Django 部署命令 | |

先按 [FastAPI 启动说明](fastapi/README.md#启动) 启动历史订单 API，再在项目根目录运行 `python3 scripts/deploy.py up`。
Django 的本机密钥存放在根目录的 `.secrets/`。
[AI 查单密钥配置](django/README.md#配置-ai-查单)

[异常处理操作说明与验收](django/README.md#订单异常处理)

## 数据库与测试

业务库和测试库均位于 `192.168.0.110`。历史订单来自 `grundf.torderdetail`，商品查询只读访问 `grundf.vitem`，新订单写入 `ecommerce_order_dev`。FastAPI 和 Django 的集成测试分别使用 `ecommerce_fastapi_test` 和 `ecommerce_django_test`，每个测试账号只对自己的测试库有权限。

初始化脚本调用 macOS 上的 MySQL 客户端，优先读取 `ORDER_MYSQL_CLIENT`，然后查找 `PATH` 中的 `mysql` 和项目内的 `.local/mysql-client/bin/mysql`。管理员登录配置默认为本机 `giant-lan`，可通过 `ORDER_ADMIN_LOGIN_PATH` 指定。测试库密码由初始化脚本生成并保存到本机 `.secrets/`。

```sh
python3 scripts/prepare_test_dbs.py
python3 scripts/run_db_tests.py
```

可传入 `fastapi` 或 `django` 单独执行一套测试。FastAPI 每次重建测试库里的夹具表，Django 使用 `--keepdb` 复用独立测试库。
