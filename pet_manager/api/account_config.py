"""Configuration for independent account and household services."""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

import httpx


def _url(name, raw):
    try:
        parsed = urlsplit(raw)
        if (
            parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None
            and "?" not in raw and "#" not in raw
            and not any(char.isspace() or ord(char) < 32 for char in raw)
            and (parsed.port is None or parsed.port > 0)
        ):
            return httpx.URL(raw.rstrip("/"))
    except (ValueError, httpx.InvalidURL):
        pass
    raise RuntimeError(f"{name} must be an absolute HTTP(S) URL without credentials, a query or fragment")


def _key(name, value):
    key = value.encode("utf-8")
    if len(key) < 32 or any(byte < 32 or byte == 127 for byte in key):
        raise RuntimeError(f"{name} must contain at least 32 bytes without control characters")
    return key


@dataclass(frozen=True, slots=True)
class AccountConfig:
    url: httpx.URL = field(repr=False)
    service_id: UUID
    key: bytes = field(repr=False)
    notify_keys: tuple[bytes, ...] = field(repr=False)
    invite_key: bytes = field(repr=False)
    stock_url: httpx.URL | None = field(repr=False)
    stock_key: bytes | None = field(repr=False)

    @classmethod
    def from_env(cls):
        def get(name):
            return os.getenv(name, "").strip()
        try:
            service_id = UUID(get("ACCOUNT_SERVICE_ID"))
        except ValueError:
            raise RuntimeError("ACCOUNT_SERVICE_ID must be a UUID") from None
        url = _url("ACCOUNT_SERVICE_URL", get("ACCOUNT_SERVICE_URL"))
        key = _key("ACCOUNT_SERVICE_KEY", get("ACCOUNT_SERVICE_KEY"))
        notify = get("ACCOUNT_NOTIFY_KEYS").split(",")
        if len(notify) > 2:
            raise RuntimeError("ACCOUNT_NOTIFY_KEYS requires one or two keys")
        notify_keys = tuple(_key("ACCOUNT_NOTIFY_KEYS", item.strip()) for item in notify)
        invite = _key("INVITE_CODE_SECRET", get("INVITE_CODE_SECRET"))
        stock_url, stock_key = get("STOCK_MANAGER_URL"), get("STOCK_MANAGER_SERVICE_KEY")
        if bool(stock_url) != bool(stock_key):
            raise RuntimeError("STOCK_MANAGER_URL and STOCK_MANAGER_SERVICE_KEY must be set together")
        stock = _url("STOCK_MANAGER_URL", stock_url) if stock_url else None
        stock_secret = _key("STOCK_MANAGER_SERVICE_KEY", stock_key) if stock_key else None
        keys = (key, invite, *notify_keys, *((stock_secret,) if stock_secret else ()))
        if len(set(keys)) != len(keys):
            raise RuntimeError("Account, notification, invitation and Stock Manager secrets must be distinct")
        return cls(url, service_id, key, notify_keys, invite, stock, stock_secret)
