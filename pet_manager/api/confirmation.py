"""Validate Stock Manager's member-removal confirmation."""

import os

import jwt

from pet_manager.api.errors import APIError


def confirmation_key() -> bytes:
    key = os.getenv("STOCK_MANAGER_CONFIRMATION_KEY", "").strip().encode("utf-8")
    if len(key) < 32:
        raise RuntimeError("STOCK_MANAGER_CONFIRMATION_KEY must be at least 32 bytes")
    return key


def verify_confirmation(token: str, key: bytes, *, account_id: int, space_id: int, member_id: int) -> None:
    try:
        claims = jwt.decode(
            token, key, algorithms=["HS256"], issuer="stock_manager", audience="pet_manager",
            subject=str(account_id), options={
                "require": ["iss", "aud", "sub", "action", "space_id", "member_id", "iat", "exp"],
                "strict_aud": True,
            },
        )
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError, RecursionError):
        pass
    else:
        if (
            all(type(claims[field]) is int for field in ("space_id", "member_id", "iat", "exp"))
            and claims["action"] == "pet_manager.remove_member"
            and claims["space_id"] == space_id
            and claims["member_id"] == member_id
            and 0 < claims["exp"] - claims["iat"] <= 300
        ):
            return
    raise APIError(403, "confirmation_invalid", "Invalid or expired confirmation")
