# 后端开发

简体中文 · [English](development.md) · [生产部署](deploy.zh-CN.md)

## 本机启动

在仓库根目录运行。需要 Python 3.11 和 Docker Compose。

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r pet_manager/requirements.lock
python -m pip check
cp .env.example .env
```

替换 `.env` 中的两处密码占位值。应用密码在 `MYSQL_PASSWORD` 和 `DATABASE_URL` 中使用同一个值。URL 中的保留字符需要进行百分号编码（percent-encoding）。Compose 将 MySQL 8.4 绑定到 `127.0.0.1:3308`。命名卷会在停机后保留数据和凭据。

设置 `ACCOUNT_SERVICE_URL`、`ACCOUNT_SERVICE_ID` 和 `ACCOUNT_SERVICE_KEY`。URL 必须为 HTTP(S) 且不能包含凭据、查询或片段。ID 来自账号服务，密钥要与账号服务分配给 Pet Manager 的密钥一致。`ACCOUNT_NOTIFY_KEYS` 接受一把或用逗号分隔的两把通知密钥，轮换期间两把都有效。

设定独立的 `INVITE_CODE_SECRET`。更换它会使未使用的邀请码失效。上述密钥各至少 32 字节，互不相同。家庭导入通过配对的 `STOCK_MANAGER_URL` 和 `STOCK_MANAGER_SERVICE_KEY` 启用。服务密钥取 Stock Manager 的 `PET_MANAGER_SERVICE_KEYS` 中一把，两个配置同时留空则不导入家庭。启动不检查任何上游是否在线。

```sh
docker compose up --wait mysql
python -m alembic upgrade head
python -m uvicorn pet_manager.api.main:create_app --factory --host 127.0.0.1 --port 8001
```

另开一个终端，检查公开端点。

```sh
curl --fail http://127.0.0.1:8001/health
```

如果用 SQLite 做本机开发，在 `.env` 中设置 `DATABASE_URL=sqlite:///./pet_manager.db`，然后运行上面的迁移和 API 启动命令。API 要求设置数据库 URL，并将数据库迁移到最新版本。在 `.env` 中设置 `API_DOCS_ENABLED=true` 后重启，可启用 `/docs`、`/redoc` 和 `/openapi.json`。

状态查询启动后立即在后台运行，之后每 60 秒运行。过去 10 分钟未完成一次完整同步时，`/api/health/account-sync` 返回 503。容器检查使用独立的 `/health`。

每日 UTC 19:00 清理。账号需在本地已观察到注销超过 20 小时，且清理前的查询明确确认注销。任何批查询失败、或确认数超过三个且占本地账号总数超过 20% 时停止清理。迁移到本地账号要求旧数据库没有空间、成员、邀请或写入回执。提示数据非空时使用新库，保留旧库。

恢复账号服务备份前运行 `python -m pet_manager.admin deleted-subjects` 导出已注销的 UUID。

## 运行测试

激活虚拟环境后，按开发锁文件安装依赖，再运行代码检查和默认的 SQLite 测试。并发写入测试使用 SQLite 文件，使两个请求各自使用独立连接。

```sh
python -m pip install -r tests/requirements.lock -c pet_manager/requirements.lock
python -m pip check
python -m ruff check .
python -m pytest -q --cov --cov-report=term-missing
```

要用 MySQL 8.4 跑同一套测试，在终端中将 `PET_MANAGER_TEST_URL` 设为一次性 MySQL 数据库的 URL。数据库名必须以 `_test` 结尾，用户需要建表和删表权限。测试会执行迁移回退和写入操作，从终端环境读取测试 URL，跳过 `.env`。

```sh
DATABASE_URL="$PET_MANAGER_TEST_URL" python -m alembic upgrade head
TEST_DATABASE_URL="$PET_MANAGER_TEST_URL" python -m pytest -q
```

## 添加迁移

更新 SQLAlchemy 模型后，在已迁移到最新版本的开发库上生成修订（revision）。检查生成的升级和回退逻辑，提交前在一次性数据库中实际执行。

```sh
python -m alembic revision --autogenerate -m "Describe the change"
python -m alembic upgrade head
python -m alembic downgrade -1
python -m alembic upgrade head
python -m alembic heads
```

始终保留一个 Alembic head。

## 家庭数据

保存需要归属日期的记录时，调用 `record_day`，传入 UTC 时间和写入当时的家庭设置。

支持最近删除的模型须继承 `Trashable` 和 `SpaceScoped`，并登记种类和取标题的函数。移到最近删除前先锁住空间。维护或恢复查询需要显式使用 `include_deleted=True`。服务启动时和每小时运行清理，彻底删除已满 30 天的记录。

## 更新依赖锁文件

安装 `uv`，按需更新 `pyproject.toml` 中的版本范围。先生成运行时锁文件，再用它约束开发锁文件。

```sh
uv pip compile pyproject.toml --universal --python-version 3.11 --no-annotate --no-header -o pet_manager/requirements.lock
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 --no-annotate --no-header -c pet_manager/requirements.lock -o tests/requirements.lock
```
