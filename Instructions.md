# 电商订单系统启动与使用

## 启动

先启动 Docker Desktop。数据库位于 `192.168.0.110`。已有 FastAPI 容器时，在项目根目录启动历史订单 API。

```sh
cd /Users/zhuqy/to-do-project/ecommerce-order
docker compose -f fastapi/compose.yml start
curl -fsS http://127.0.0.1:8000/health/ready
```

首次启动 FastAPI 时，按[历史订单 API 启动说明](fastapi/README.md#启动)通过终端隐藏输入提供具备读取权限的 MySQL 账号密码。首次初始化 Django 开发库时，按[数据库与测试说明](README.md#数据库与测试)配置 macOS 的 MySQL 客户端和管理员登录路径，再运行 `python3 scripts/prepare_dev_db.py`。

```sh
ORDER_AI_WORKFLOW_V2=1 python3 scripts/deploy.py up
curl -fsS http://127.0.0.1:8080/health/ready/
```

## 使用工作台

- 在[新订单](http://127.0.0.1:8080/)中查看开发库订单。新建时搜索并选择商品，页面带入商品编码 `vitem.SITEM_CODE` 和商品名称，手动填写数量和单价。
- 在[历史订单](http://127.0.0.1:8080/history/)和[商品查询](http://127.0.0.1:8080/products/)中只读查询。也可以在 [FastAPI 文档](http://127.0.0.1:8000/docs)中调试筛选及汇总接口。
- 在 [AI 查单](http://127.0.0.1:8080/assistant/)中输入「状态码 20 的历史订单有多少」。选择或更新模型密钥后，按上面的 Django 命令重新部署。[DeepSeek 或 OpenAI 配置](django/README.md#配置-ai-查单)
- 在[订单异常处理](http://127.0.0.1:8080/exceptions/)中，经办人登录后选择订单来源、录入订单号并分析。工单展示建议、规则和证据，可手动发起「补充调查」。开发库订单的取消申请由独立复核人批准。[经办与复核账号说明](django/README.md#订单异常处理)

## 配置 LangSmith 合成评测

打开 [LangSmith 设置](https://smith.langchain.com/settings)，进入 **API Keys**，创建 **Personal Access Token**，将 **Default Workspace** 设为要验收的工作区。[LangSmith API Key 文档](https://docs.langchain.com/langsmith/create-account-api-key)

在项目根目录运行以下第一条命令，在隐藏提示中粘贴密钥并回车。脚本将密钥保存在项目本机的 `.secrets/langsmith_api_key`，权限为 `600`。配置生效后可以直接运行云端评测，无需重启工作台。

```sh
python3 scripts/deploy.py langsmith-key
python3 scripts/deploy.py workflow-eval --langsmith
```

在 LangSmith 的 **Tracing Projects** 打开 `order-workflow-synthetic`。一次评测产生 4 条合成工单的根追踪，每条带 1 个 `fixture_passed` 评分。命令会从云端回读确认这批结果，并检查该项目的根追踪是否都来自固定合成场景。模型密钥沿用项目现有配置，真实工单的运行日志留在本机。若只想在本机运行固定合成样例，使用 `python3 scripts/deploy.py workflow-eval`。
