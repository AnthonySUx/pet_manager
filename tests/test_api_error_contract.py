import logging
import re
from typing import Annotated

import pytest
from fastapi import Body, HTTPException
from fastapi.testclient import TestClient

from pet_manager.api.errors import APIError
from pet_manager.api.main import create_app


def test_public_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


@pytest.mark.parametrize(("method", "path", "status", "code", "detail"), [
    ("GET", "/missing", 404, "not_found", "Not Found"),
    ("POST", "/health", 405, "method_not_allowed", "Method Not Allowed"),
])
def test_http_error_envelope(client, method, path, status, code, detail):
    response = client.request(method, path)
    assert response.status_code == status
    assert response.json() == {"code": code, "params": {}, "detail": detail}
    if status == 405:
        assert response.headers["allow"] == "GET"


def test_http_error_keeps_headers(app, client):
    @app.get("/challenge")
    def challenge():
        raise HTTPException(401, "Sign in", headers={"WWW-Authenticate": "Bearer"})

    response = client.get("/challenge")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"code": "unauthorized", "params": {}, "detail": "Sign in"}


def test_api_error_envelope(app, client):
    @app.get("/conflict")
    def conflict():
        raise APIError(409, "write_conflict", "Update conflict", revision=7)

    response = client.get("/conflict")
    assert response.status_code == 409
    assert response.json() == {
        "code": "write_conflict", "params": {"revision": 7}, "detail": "Update conflict",
    }


def test_validation_does_not_expose_request_values(app, client):
    @app.post("/validate")
    def validate(secret: Annotated[str, Body(embed=True, pattern="^expected$")]):
        return secret

    response = client.post("/validate", json={"secret": "private-api-key"})
    assert response.status_code == 422
    assert "private-api-key" not in response.text
    assert response.json() == {
        "code": "validation_error",
        "params": {"errors": [{"loc": ["body", "secret"], "type": "string_pattern_mismatch"}]},
        "detail": "Invalid request",
    }


def test_unexpected_error_is_logged_without_leaking_details(app, client, caplog):
    subject = "f884729f-113a-495b-802e-a57407abf6fd"
    token = "secret-test-token-12345678901234567890123456"

    def fail():
        private_diagnostic = f"private database diagnostic for subject {subject} with token {token}"
        raise RuntimeError(private_diagnostic)

    @app.get("/crash")
    def crash():
        fail()

    response = client.get("/crash")
    assert response.status_code == 500
    assert response.json() == {"code": "internal_error", "params": {}, "detail": "Internal server error"}
    assert "RuntimeError" in caplog.text
    for function in ("crash", "fail"):
        assert re.search(rf"test_api_error_contract\.py:\d+ in {function}\b", caplog.text)
    for marker in ("private database diagnostic", subject, token):
        assert marker not in response.text and marker not in caplog.text
    assert "private_diagnostic" not in caplog.text
    assert __file__ not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_uvicorn_access_log_keeps_path_status_and_strips_query(app, caplog):
    access = logging.getLogger("uvicorn.access")
    original_filters = list(access.filters)
    with caplog.at_level(logging.INFO, logger="uvicorn.access"), TestClient(app):
        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:50000", "GET",
                    "/health?key=query-private-value", "1.1", 200)
    assert 'GET /health HTTP/1.1" 200' in caplog.text
    assert "query-private-value" not in caplog.text
    assert access.filters == original_filters


@pytest.mark.parametrize("enabled", [False, True])
def test_docs_are_opt_in(migrated_database, monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv("API_DOCS_ENABLED", "true")
    with TestClient(create_app(engine=migrated_database)) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == (200 if enabled else 404)


def test_health_has_no_cors_headers(client):
    response = client.get("/health", headers={"Origin": "https://example.invalid"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
