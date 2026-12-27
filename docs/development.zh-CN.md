# 后端开发

简体中文 · [English](development.md)

生产环境请参阅[部署说明](deploy.zh-CN.md)。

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

将 `STOCK_MANAGER_URL` 设为 Stock Manager 的基础 URL。两个 API 都在本机运行时用 `http://127.0.0.1:8000`。在 Docker 中使用 API 容器能访问的 URL。该 URL 必须使用 HTTP 或 HTTPS，且不能带用户凭据、查询参数或片段。Pet Manager 启动时要求提供此配置。公开的 `/health` 端点不会请求 Stock Manager。

将 `STOCK_MANAGER_CONFIRMATION_KEY` 设为与 Stock Manager 中的 `PET_MANAGER_CONFIRMATION_KEY` 相同的值。使用独立的至少 32 字节的密钥。在启动前替换占位值。该密钥用于核对移除成员的确认凭证，只应保存在两个后端。更换密钥会让未使用的邀请码失效。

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

`STOCK_MANAGER_SERVICE_KEY` 为空时关闭每晚账号清理。启用时使用与 Stock Manager 的 `PET_MANAGER_SERVICE_KEY` 相同的服务密钥，并让 `STOCK_MANAGER_URL` 指向能访问其内部接口的地址。服务密钥至少 32 字节，且必须与确认密钥不同。

清理最早在下一个 UTC 19:00 运行。只有连续两次有效的夜间查询都确认账号不存在，且间隔至少 20 小时，才会清理。有效回答确认账号存在时取消等待。任一批失败、所有账号都不存在，或不存在的账号超过三个且占查询总数的比例超过 20% 时，数据和等待确认均保持原样。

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
