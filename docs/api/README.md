# M0 API contract

English · [简体中文](README.zh-CN.md)

The agreement between the backend and the iOS app for milestone M0. Change it only in a pull request that both owners approve.

- [pet-manager.yaml](pet-manager.yaml): the Pet Manager API.
- [stock-manager-additions.yaml](stock-manager-additions.yaml): the three endpoints to add to stock\_manager.

## Which server to call

| What the app does | Server | Endpoint |
| --- | --- | --- |
| Get the salt before signing in | stock\_manager (exists) | `POST /api/auth/prelogin` |
| Sign in, register | stock\_manager (exists) | `POST /api/auth/login`, `POST /api/auth/register` |
| Email code, reset the password | stock\_manager (exists) | `POST /api/auth/email-code`, `POST /api/auth/reset-password` |
| Sign out | stock\_manager (exists) | `POST /api/auth/logout` |
| Read or change the account | stock\_manager (exists) | `GET`, `PATCH /api/account` |
| Confirm the password before removing a member | stock\_manager (**new**) | `POST /api/account/confirmations` |
| Everything else | Pet Manager | [pet-manager.yaml](pet-manager.yaml) |

The other two new endpoints are called by the Pet Manager backend, never by the app.

Both servers accept the same session token: `Authorization: Bearer <token>`. The password never leaves the phone. The app sends an `auth_key` derived from it, only to stock\_manager, computed exactly as in the Stock Manager app. An existing account cannot sign in if the derivation differs.

## Rules for every Pet Manager request

- **Space:** requests for members, settings, activity and recently deleted carry `X-Space-Id`. Paths under `/api/spaces` and `/api/invitations` do not.
- **Retries:** every write carries an `Idempotency-Key`, a lowercase UUID. Use the same one when retrying. The only exception is `POST /api/spaces/{space_id}/invites`.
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

## Main flows

**First sign-in**

1. Sign in at stock\_manager and store the token in the Keychain.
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
2. `POST /api/account/confirmations` at stock\_manager returns a confirmation valid for 5 minutes.
3. `DELETE /api/spaces/{space_id}/members/{member_id}` at Pet Manager, with the confirmation in `X-Action-Confirmation`.

**Leaving:** `POST /api/spaces/{space_id}/leave`. If it returns 409 `last_member_confirmation_required`, say that all records will be deleted and ask again before sending `delete_household: true`. The household is deleted only if no one else is in it at that moment. Otherwise the caller just leaves.
