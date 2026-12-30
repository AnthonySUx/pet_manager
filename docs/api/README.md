# M0 API contract

English · [简体中文](README.zh-CN.md)

The agreement between the backend and the iOS app for milestone M0. Change it only in a pull request that both owners approve.

The M1 endpoints are in [m1.md](m1.md).

- [pet-manager.yaml](pet-manager.yaml) defines local households, members and invitations.
- The [account service repository](https://github.com/AnthonySUx/account_service) defines login, status and account endpoints in `account-service.yaml` and `app-integration.yaml`.

## Which server to call

| Action | Server | Endpoint |
| --- | --- | --- |
| Discover the account service | Pet Manager | `GET /api/auth/config` |
| Get a salt, sign in, register | Account service | `POST /v1/prelogin`, `/v1/login`, `/v1/register` |
| Send a code, reset a password | Account service | `POST /v1/email-codes`, `/v1/password-reset` |
| Exchange the login code | Pet Manager | `POST /api/auth/session` |
| Sign out the current device | Pet Manager | `DELETE /api/auth/session` |
| Read and edit the local account | Pet Manager | `GET /api/account`, `PATCH /api/account` |
| Request a member-removal confirmation | Account service | `POST /v1/confirmations` |

The password stays on the phone, and the derived `auth_key` only goes to the account service. Pet Manager issues and verifies its own bearer tokens locally. Household imports use backend service credentials to query Stock Manager.

## Rules for every Pet Manager request

- **Space:** requests for members, settings, activity and recently deleted carry `X-Space-Id`. Paths under `/api/spaces` and `/api/invitations` do not.
- **Retries:** send a lowercase UUID `Idempotency-Key` with household writes, except `POST /api/spaces/{space_id}/invites`. Reuse the key for a retry. `PATCH /api/account` also requires a UUID key.
- **Errors:** always `{"code", "params", "detail"}`. Check `code` before the status, because one status can need different actions. Show text based on `code`, in the app's language. `detail` is for debugging.
- **New values:** ignore unknown fields, and do not fail on unknown `action` or `kind` values.

| Status | What the app does |
| --- | --- |
| 401 `session_invalid` | Go to the sign-in page |
| 404 `space_not_found` | Read the space list again and switch to the personal space |
| 409 `last_member_confirmation_required` | Say that all records will be deleted, ask again, then send `delete_household: true` |
| 409 `source_household_unavailable` | Offer an invitation code instead |
| 409, any other `code` | Someone changed it first, or it was already applied. Refresh and show the current state |
| 422 `validation_error` | A field, header or parameter is missing or invalid. This is usually a bug in the app. It can happen on any endpoint |
| 503 `account_service_unavailable` | Stay signed in, keep unsent writes, try again later |
| 503 `stock_manager_unavailable` | Skip household import or direct invitations for now |

## Main flows

**First sign-in**

1. Get a login code from the account service, exchange it at Pet Manager, and store the Pet Manager token in the Keychain.
2. `GET /api/spaces`. The personal space already exists. If its settings have no time zone, send the phone's time zone with `PATCH /api/household-settings`.
3. `GET /api/spaces/import-candidates` and ask which households to open. On 503, skip this step.
4. `POST /api/spaces/import` with the ticked ones, and show each result.
5. For each opened household, `GET /api/spaces/{space_id}/invite-candidates`, ask who to invite, then `POST /api/spaces/{space_id}/invites`.

**Accepting an invitation:** `GET /api/invitations`, then accept or decline. With a code, `POST /api/spaces/join`.

**When invitations end**

- A code works once and expires after 7 days. An invitation sent to a member ends when it is answered or withdrawn.
- When someone joins in any way, all pending invitations sent to them for that household end.
- When someone leaves or is removed, the unused codes they created stop working.
- A code created by someone else works for anyone who has it. After removing a member, offer to review the pending codes and withdraw them.

**Removing a member**

1. The creator enters their password. The app derives the `auth_key`.
2. `POST /v1/confirmations` at the account service returns a confirmation code valid for 5 minutes.
3. `DELETE /api/spaces/{space_id}/members/{member_id}` at Pet Manager, with the code in `X-Action-Confirmation` and an `Idempotency-Key`.

**Leaving:** `POST /api/spaces/{space_id}/leave`. If it returns 409 `last_member_confirmation_required`, say that all records will be deleted and ask again before sending `delete_household: true`. The household is deleted only if no one else is in it at that moment. Otherwise the caller just leaves.
