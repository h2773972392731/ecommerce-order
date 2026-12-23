# Django 订单工作台

Nginx 提供浏览器入口和静态文件，Gunicorn 运行 Django。新订单使用 `192.168.0.110:3306/ecommerce_order_dev`，历史订单读取同机运行的 FastAPI，AI 助手走历史订单汇总接口。

- [打开订单工作台](http://127.0.0.1:8080/)
- [查询历史订单](http://127.0.0.1:8080/history/)
- [打开 AI 查单助手](http://127.0.0.1:8080/assistant/)

在[新建订单](http://127.0.0.1:8080/orders/new/)的明细中搜索并选择商品，页面会带入 `vitem.SITEM_CODE` 和商品名称。数量和单价需手填。编码和名称随订单明细保存。旧明细没有已核对的商品编码时，详情显示「未匹配」。

## 启动与停止

先按[历史订单 API 的说明](../fastapi/README.md)启动现有 FastAPI。Django 加入它的 Docker 网络，并通过 `http://api:8000` 调用。

以下命令从本目录运行。初次部署时，脚本通过 macOS MySQL 客户端和本机登录配置 `giant-lan` 初始化远端开发库，对应用账户授权，并将生成的密钥保存到权限为 `700` 的 `.secrets/`。[客户端与登录配置](../README.md#数据库与测试)

```sh
python3 ../scripts/prepare_dev_db.py
python3 ../scripts/deploy.py up
python3 ../scripts/deploy.py status
```

`up` 会构建镜像、执行开发库迁移并等待应用健康。开发库订单保存在远端 MySQL，可在容器重建后继续查询。运行以下命令停止本机 Django 服务。

```sh
python3 ../scripts/deploy.py down
```

## 配置 AI 查单

在终端通过隐藏输入保存所选服务商的 API Key，再重新启动容器。用 `deepseek-key` 选择 DeepSeek，默认模型为 `deepseek-flash`。[获取 DeepSeek API Key](https://platform.deepseek.com/api_keys) · [DeepSeek 工具调用文档](https://api-docs.deepseek.com/guides/tool_calls/)

`deepseek-key` 会先调用 DeepSeek 的模型列表接口验证密钥，通过后才保存。页面出现认证失败时，从 DeepSeek 开放平台创建新密钥，并将完整密钥粘贴到终端的隐藏输入中。[DeepSeek 错误码](https://api-docs.deepseek.com/zh-cn/quick_start/error_codes/)

```sh
python3 ../scripts/deploy.py deepseek-key && env -u DEEPSEEK_API_KEY python3 ../scripts/deploy.py up
```

用 `openai-key` 可以选择 OpenAI，默认模型为 `gpt-5.4-mini`。脚本分别存放两家的密钥。也可以在启动所选服务时通过对应的 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY` 提供密钥，通过 `DEEPSEEK_MODEL` 或 `OPENAI_MODEL` 指定模型。[获取 OpenAI API Key](https://platform.openai.com/api-keys)

尝试输入「状态码 20 的历史订单有多少，合计金额是多少？」页面会显示实际生效的 `state_code=20`、订单数、明细数和金额。模型负责从问题生成工具参数，Django 从历史订单 API 取回并展示汇总数据。

## 订单异常处理

从项目根目录部署并创建经办、复核两个本机演示账号。

```sh
python3 scripts/deploy.py up
python3 scripts/deploy.py workflow-users
```

账号 `order-operator` 和 `order-reviewer` 的随机密码分别保存在项目根目录的 `.secrets/workflow_operator_password` 和 `.secrets/workflow_reviewer_password`，文件权限均为 `600`。打开[订单异常处理](http://127.0.0.1:8080/exceptions/)，使用经办账号录入订单来源、订单号、异常类型和可选备注。工单展示订单事实、模型选择的建议、引用规则的原文和版本。失败的工单可从详情重试。

开发库订单详情的「申请取消」会预填工单。经办人分析后提交复核，再退出并用复核账号登录，打开待复核记录、填写意见并批准或驳回。批准时 Django 在事务内检查开发库身份与订单状态，同时保留复核记录。历史订单用于只读核对。

知识库位于 `orders/workflow_rules.json`，规则是演示口径。Docker 内网的 `order-mcp` 通过令牌保护，唯一工具按精确订单号读取 FastAPI 详情。配置沿用 AI 查单的模型和 API Key。发给模型的是演示规则、订单来源、状态、明细数量及异常标记。订单号、金额和备注存留在本机订单系统中。

查看工作流日志可以按请求 ID 查询 `event=workflow_analysis` 或 `event=workflow_review`。时延使用毫秒记录 MCP、检索、模型和分析总耗时。

```sh
docker compose -f django/compose.yml logs --since 10m web order-mcp
```

可通过开发环境中的 `python manage.py workflow_benchmark` 重跑真实历史样本。命令从标准输入读取四个 `{"number":"订单号","negative":true或false}` 项组成的 JSON 数组，要求两笔负金额和两笔常规订单，每笔调用模型五次。输出不含订单号。验收结果见[脱敏验收记录](workflow-acceptance.md)。

### LangChain 工作流与补充调查

从项目根目录执行 `ORDER_AI_WORKFLOW_V2=1 python3 scripts/deploy.py up` 启用新版分析。LangGraph 编排订单读取、JSON 规则检索、建议生成和引用校验。LangChain 调用与 AI 查单共用配置的 DeepSeek 或 OpenAI 模型。旧分析入口可用 `ORDER_AI_WORKFLOW_V2=0` 恢复，工单和审批记录保留。

生成处理建议后，原经办人可在工单详情点「补充调查」。Deep Agents 使用已保存的脱敏事实和命中规则，输出待核对的凭据、需补充的资料及引用。可以单独重试补充调查。取消订单仍由 Django 的双人复核执行，只能写入授权开发库。

真实工单的运行信息留在本地日志。LangSmith 使用独立容器执行固定合成夹具，评测容器只收到所需的模型和评测凭据。先构建工作台镜像，再从项目根目录运行下面的命令。

```sh
python3 scripts/deploy.py workflow-eval
python3 scripts/deploy.py langsmith-key
python3 scripts/deploy.py workflow-eval --langsmith
```

第一条在本机容器运行合成评测，调用当前配置的模型 API 并输出结果。后两条用于保存本机 LangSmith 密钥和向 `order-workflow-synthetic` 发送合成追踪及每个样例的评分。工作台容器无需 LangSmith 密钥。

## 测试及日志

测试使用远端的 `ecommerce_django_test` 和专用账号，Django 在该库内运行迁移及测试清理。初次运行前在项目根目录初始化测试库。[测试库配置](../README.md#数据库与测试)

```sh
python3 ../scripts/run_db_tests.py django
```

```sh
curl -i http://127.0.0.1:8080/health/ready/
docker compose logs --since 5m nginx web
```

从响应头获取 `X-Request-ID`，在 Nginx 和 Django 的日志查找同一请求。`component=openai` 或 `component=deepseek` 标记模型调用，`component=legacy_api` 标记历史订单 API 请求。
