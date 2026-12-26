from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from pet_manager.api.main import create_app

_OPERATIONS = (
    ("/api/household-settings", "get"),
    ("/api/household-settings", "patch"),
    ("/api/activity", "get"),
    ("/api/trash", "get"),
    ("/api/trash/{kind}/{record_id}/restore", "post"),
)
_ANNOTATIONS = {"description", "example", "examples", "title"}


def _resolve(document, fragment):
    while "$ref" in fragment:
        reference = fragment["$ref"]
        assert reference.startswith("#/")
        fragment = document
        for segment in reference[2:].split("/"):
            fragment = fragment[segment]
    return fragment


def _schema(document, fragment):
    fragment = _resolve(document, fragment)
    if isinstance(fragment.get("type"), list):
        types = fragment["type"]
        assert len(types) == 2 and "null" in types
        fragment = {"anyOf": [{"type": kind} for kind in types]}
    result = {}
    for key, value in fragment.items():
        if key in _ANNOTATIONS:
            continue
        if key == "properties":
            value = {name: _schema(document, field) for name, field in value.items()}
        elif key in {"items", "additionalProperties"} and isinstance(value, dict):
            value = _schema(document, value)
        elif key in {"oneOf", "anyOf"}:
            # The documented alternatives are disjoint, including the nullable objects.
            value = [_schema(document, option) for option in value]
            assert len({option["type"] for option in value}) == len(value)
            key = "anyOf"
        elif key == "required":
            value = sorted(value)
        result[key] = value
    return result


def _parameters(document, operation):
    result = {}
    for entry in operation.get("parameters", []):
        parameter = _resolve(document, entry)
        key = (parameter["in"], parameter["name"])
        assert key not in result
        result[key] = (parameter.get("required", False), _schema(document, parameter["schema"]))
    return result


def _content(document, entry):
    entry = _resolve(document, entry)
    return {mime: _schema(document, value["schema"]) for mime, value in entry.get("content", {}).items()}


@pytest.fixture(scope="module")
def documented():
    contract = Path(__file__).parents[1] / "docs" / "api" / "pet-manager.yaml"
    return yaml.safe_load(contract.read_text())


def test_live_openapi_matches_household_contract(migrated_database, documented):
    with TestClient(create_app(engine=migrated_database, docs_enabled=True)) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    generated = response.json()

    for path, method in _OPERATIONS:
        expected = documented["paths"][path][method]
        actual = generated["paths"][path][method]
        context = f"{method.upper()} {path}"
        assert actual["operationId"] == expected["operationId"], context
        assert actual.get("security", generated.get("security")) == expected.get(
            "security", documented.get("security"),
        ), context
        assert _parameters(generated, actual) == _parameters(documented, expected), context
        assert set(actual["responses"]) == set(expected["responses"]), context
        for status in expected["responses"]:
            assert _content(generated, actual["responses"][status]) == _content(
                documented, expected["responses"][status],
            ), (context, status)
        if "requestBody" in expected:
            actual_body, expected_body = actual["requestBody"], expected["requestBody"]
            assert actual_body["required"] == expected_body["required"], context
            assert _content(generated, actual_body) == _content(documented, expected_body), context
        else:
            assert "requestBody" not in actual, context
