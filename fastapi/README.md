# 电商订单查询 API

Python 3.12、FastAPI 和 MySQL。默认从 `192.168.0.110:3306` 的 `grundf.torderdetail` 读取真实订单。每次数据库操作使用只读事务。Compose 将 API 发布在本机回环地址。

通过 Django 后台也可以浏览历史订单，并在独立开发库创建及取消新单。后台的 AI 查单助手调用这里的汇总接口。[Django 订单工作台说明](../django/README.md)

## 启动

在此目录运行 Docker Compose。以下密码读取命令适用于 macOS 的 zsh 和 bash。Compose 从当前 Shell 读取密码，应用容器从 `/run/secrets/db_password` 读取。[Docker Compose 密钥文档](https://docs.docker.com/reference/compose-file/secrets/)

```sh
printf '请输入 MySQL 密码 '
IFS= read -rs ORDER_DB_PASSWORD
printf '\n'
export ORDER_DB_PASSWORD
docker compose up -d --build --wait
unset ORDER_DB_PASSWORD
```

可在启动前设定 `ORDER_DB_HOST`、`ORDER_DB_PORT`、`ORDER_DB_NAME`、`ORDER_DB_USER` 或 `ORDER_API_PORT`。默认数据库用户为 `root`，也接受具备 `SELECT` 权限的现有账户。每次重新创建容器时需重新提供密钥。使用 `docker compose down` 停止本项目。

## 联调

先在 `GET /orders` 查询一条记录，再将返回的 `order_no` 传给 `GET /orders/{order_no}`。[打开 Swagger UI](http://127.0.0.1:8000/docs)

```sh
curl -fsS 'http://127.0.0.1:8000/health/ready'
curl -fsS 'http://127.0.0.1:8000/orders?state_code=20&limit=2&offset=0'
curl -fsS 'http://127.0.0.1:8000/orders/summary?state_code=20'
```

- `GET /orders` 支持 `order_no` 精确查询和 `state_code` 筛选。`limit` 默认 20，最大 100。响应包含 `has_more`，可据此继续翻页。
- `GET /orders/{order_no}` 返回摘要和全部商品明细。按三个原始明细序号排序。下单时间取该订单明细中最早的非空 `ORDER_DATE`，沿用原库的时间字符串。状态码沿用原值，例如 `10`、`20`、`40`。
- `GET /orders/summary` 汇总分页前的筛选结果。任一明细状态匹配就纳入整个订单。金额以十进制字符串表示，按 `ORDER_AMT` 求和，包含负值。遇到空值或非法金额时，受影响的金额返回 `null`，`invalid_amount_count` 返回异常明细数。空结果金额为 `"0"`。

`GET /products` 只读访问 `grundf.vitem`。可传入 `q` 按商品编码（`SITEM_CODE`）、商品名称、型号或品牌搜索，留空时返回全部有编码的商品。`limit` 默认 20，最大 100，`offset` 默认 0。商品与历史订单详情的 `item_code` 都使用目录里的 `SITEM_CODE`，兼容字段 `subitem_code` 返回同一值。无法匹配商品目录的历史订单明细返回空编码。

## 测试和排障

测试连接 `192.168.0.110` 的 `ecommerce_fastapi_test`，由专用账号在该库装入夹具。初次运行前在项目根目录初始化测试库。[测试库配置](../README.md#数据库与测试)

```sh
python3 ../scripts/run_db_tests.py fastapi
python3 tests/smoke.py
```

收到 `503` 时，先检查 `/health/live` 和 `/health/ready`。进程正常且数据库正常时，两者均返回 `200`。数据库故障时存活检查仍返回 `200`，就绪检查和订单接口返回 `503`。从响应头取出 `X-Request-ID`，在容器日志中定位同一个请求。

```sh
curl -i 'http://127.0.0.1:8000/health/ready'
docker compose logs --since 5m api
```

| 日志事件 | 检查项 |
| --- | --- |
| `db_connection` | MySQL 地址、端口和 Docker 容器到局域网的连通性 |
| `db_auth` | 用户、密钥和表的 `SELECT` 权限 |
| `db_schema` | 库名、`torderdetail` 表和应用使用的字段 |

临时故障演练使用独立 Compose 项目名和本机端口。按启动步骤将密码读入当前 Shell，然后运行以下命令。联调脚本会等待进程启动，随后可检查日志、恢复真实库配置并关闭临时项目。

```sh
ORDER_DB_HOST=127.0.0.1 ORDER_DB_PORT=1 ORDER_API_PORT=8001 \
  docker compose -p ecommerce-order-api-rehearsal up -d --build
python3 tests/smoke.py \
  --base-url http://127.0.0.1:8001 --db-down
docker compose -p ecommerce-order-api-rehearsal logs api

ORDER_DB_HOST=192.168.0.110 ORDER_DB_PORT=3306 ORDER_API_PORT=8001 \
  docker compose -p ecommerce-order-api-rehearsal up -d --force-recreate --wait
python3 tests/smoke.py \
  --base-url http://127.0.0.1:8001
docker compose -p ecommerce-order-api-rehearsal down
unset ORDER_DB_PASSWORD
```
