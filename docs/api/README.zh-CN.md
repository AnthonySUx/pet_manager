# M0 接口约定

[English](README.md) · 简体中文

M0 阶段后端和 iOS 之间的约定。要改只能通过 PR，并且两人都确认。

- [pet-manager.yaml](pet-manager.yaml)：Pet Manager 的接口。
- [stock-manager-additions.yaml](stock-manager-additions.yaml)：stock\_manager 要新加的三个接口。

## 请求发给哪个服务器

| app 要做的事 | 服务器 | 接口 |
| --- | --- | --- |
| 登录前取盐值（salt） | stock\_manager（已有） | `POST /api/auth/prelogin` |
| 登录、注册 | stock\_manager（已有） | `POST /api/auth/login`、`POST /api/auth/register` |
| 邮箱验证码、重设密码 | stock\_manager（已有） | `POST /api/auth/email-code`、`POST /api/auth/reset-password` |
| 退出登录 | stock\_manager（已有） | `POST /api/auth/logout` |
| 读取或修改账号 | stock\_manager（已有） | `GET`、`PATCH /api/account` |
| 移除成员前确认密码 | stock\_manager（**新加**） | `POST /api/account/confirmations` |
| 其他全部 | Pet Manager | [pet-manager.yaml](pet-manager.yaml) |

另外两个新接口由 Pet Manager 后端调用，app 不调用。

两个服务器用同一个登录令牌：`Authorization: Bearer <token>`。密码不离开手机，app 只把由密码算出的 `auth_key` 发给 stock\_manager，算法和 Stock Manager app 完全一样。算法不一致的话，已有账号会登录不了。

## 每个 Pet Manager 请求的规则

- **空间**：成员、设置、动态、最近删除的请求要带 `X-Space-Id`。`/api/spaces` 和 `/api/invitations` 开头的不用带。
- **重试**：每次写入都带 `Idempotency-Key`，用小写的 UUID，重试时用同一个。唯一的例外是 `POST /api/spaces/{space_id}/invites`。
- **错误**：格式固定为 `{"code", "params", "detail"}`。先看 `code` 再看状态码，因为同一个状态码可能要做不同的事。app 按 `code` 用自己的语言显示提示，`detail` 只用来调试。
- **新增的值**：遇到不认识的字段就忽略，遇到不认识的 `action` 或 `kind` 也不能报错。

| 状态 | app 怎么做 |
| --- | --- |
| 401 `session_invalid` | 回到登录页 |
| 404 `space_not_found` | 重新读取空间列表，切换到个人空间 |
| 409 `last_member_confirmation_required` | 写明全部记录都会删除，再问一次，确认后带上 `delete_household: true` |
| 409 `source_household_unavailable` | 改用邀请码 |
| 409，其他 `code` | 别人先改了，或已经生效过。刷新后显示现在的状态 |
| 422 `validation_error` | 字段、请求头或参数缺少或不合规，一般是 app 的错误。任何接口都可能返回 |
| 503 `account_service_unavailable` | 保持登录，留着没发出的写入，稍后再试 |

## 主要流程

**第一次登录**

1. 在 stock\_manager 登录，令牌存进钥匙串（Keychain）。
2. `GET /api/spaces`，这时个人空间已经建好。如果它的设置里还没有时区，用 `PATCH /api/household-settings` 把手机的时区传上去。
3. `GET /api/spaces/import-candidates`，问用户要开启哪些家庭。返回 503 时跳过这一步。
4. 把勾选的传给 `POST /api/spaces/import`，逐个显示结果。
5. 每个开启的家庭，用 `GET /api/spaces/{space_id}/invite-candidates` 取名单，问要邀请谁，再调 `POST /api/spaces/{space_id}/invites`。

**接受邀请**：`GET /api/invitations`，再选接受或拒绝。有邀请码时用 `POST /api/spaces/join`。

**邀请什么时候失效**

- 邀请码只能用一次，7 天过期。直接发给成员的邀请，在对方处理或被撤回后失效。
- 不管用哪种方式加入，发给这个人的、这个家庭的待处理邀请全部失效。
- 有人退出或被移除时，对方生成的、还没用的邀请码全部失效。
- 别人生成的邀请码，谁拿到都能用。移除成员后，提示用户检查还没用的邀请码，需要时撤回。

**移除成员**

1. 创建人输入自己的密码，app 算出 `auth_key`。
2. 调 stock\_manager 的 `POST /api/account/confirmations`，拿到 5 分钟内有效的凭证。
3. 调 Pet Manager 的 `DELETE /api/spaces/{space_id}/members/{member_id}`，凭证放在 `X-Action-Confirmation` 里。

**退出家庭**：`POST /api/spaces/{space_id}/leave`。如果返回 409 `last_member_confirmation_required`，要写明全部记录都会删除，再问一次，确认后才带上 `delete_household: true`。只有那一刻家里没有别人时才会删除家庭，否则只是自己退出。
