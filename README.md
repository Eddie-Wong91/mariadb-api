# Walmart MariaDB API

一个 FastAPI 服务处理五个独立采集任务，使用同一 MariaDB 运行账号。Accio 本地脚本只需要服务地址。

## 部署

1. 从 `.env.example` 创建服务端 `.env`，设置数据库参数。容器内的 `127.0.0.1` 指容器自身，外部数据库请设置可达的主机名。
2. 在容器外维护 MariaDB 表结构，确保已有当前版本所需的业务表和回执表 `api_request_receipts`。执行 `docker compose build` 构建 API 镜像。
3. 执行 `docker compose up -d api`。运行账号需对本应用表具备 SELECT、INSERT、UPDATE、DELETE 权限。Compose 默认将本机 `127.0.0.1:30004` 映射到容器的 `8000` 端口。供其他内网机器访问时，在服务端 .env 中将 SNAPSHOT_BIND_IP 设置为宿主机的内网网卡地址。
4. 在 Accio 执行环境配置 `SNAPSHOT_API_URL`（例如 `http://192.168.1.20:30004`）。每个 skill 的 `scripts/submit.py health` 检查 API 和数据库连通性，以及回执表是否可读。

本地启动可安装 `requirements.txt`，然后运行 `uvicorn api:app`。项目改名后请重建原有虚拟环境。

## 接口

`GET /openapi.json` 提供完整请求字段。每个任务具有独立前缀 `/v1/{task}`，任务为 natural-search、sponsored-search、competitor-rank、competitor-item、inventory。

| 操作 | 方法和路径（相对任务前缀） | 请求 |
|---|---|---|
| 登记 | POST /start | 来源和本次完整目标 |
| 写入 | POST /submit | run_id 及完整关键词批次或单商品 row |
| 失败 | POST /fail | run_id、目标和失败详情 |
| 结束 | POST /finish | run_id |
| 核对回执 | GET /receipts/{uuid} | 成功返回原业务回执，未提交返回 404 |

每个 POST 需要 UUID 格式的 Idempotency-Key。同一标识和同一校验后的请求返回原回执，冲突返回 409。回执和业务操作在同一个 InnoDB 事务提交。两个不同任务运行的有效结果按原有每日唯一键更新，Sponsored 按日和关键词整批替换。没有采集时间优先覆盖规则。回执表应与业务数据一起备份；删除旧回执会解除相应请求的重放保护。

## Accio 提交脚本

五份 skill 各自携带独立可执行的标准库脚本，维护源文件在 `client/submit.py`。选择一个本次执行独占的本地目录（可用 UUID），所有动作传相同的 `--state`，登记前即可保存请求。

```text
python scripts/submit.py health
python scripts/submit.py start --state <execution-dir> --input <start.json>
python scripts/submit.py submit --state <execution-dir> --input <result.json>
python scripts/submit.py finish --state <execution-dir> --input <finish.json>
python scripts/submit.py resume --state <execution-dir>
```

可将 JSON 通过 UTF-8 标准输入传入。成功时 stdout 返回业务回执；失败时退出码为 1，详情输出至 stderr。待确认的原请求保存在执行目录的 `pending/request.json`。恢复时先查询服务端回执，未找到才用原标识重放。成功后先保存最近回执至 `receipt.json` 再清理 pending。确定的 422 校验错误应核对输入，人工保留并移开被拒请求后用新标识提交修正数据。不得对结果未知的请求这样处理。Excel 和库存内部进度仍由各 skill 按原规则维护。

## 验证

安装依赖及测试客户端 `httpx` 后执行 `python -m unittest discover -s tests`。采集契约测试依赖旁边的 `walmart/accio` 目录。数据库集成用例在 `tests/integration_*.py`，应在已迁移的独立测试库执行。
