"""Describe household inputs whose validation uses domain errors."""

from fastapi import FastAPI

from pet_manager.api.space_services import MAX_ID

_ID = {"type": "integer", "minimum": 1, "maximum": MAX_ID}
_SPACE = {"name": "X-Space-Id", "in": "header", "required": True, "schema": _ID}
_KEY = {
    "name": "Idempotency-Key", "in": "header", "required": False,
    "schema": {"type": "string", "format": "uuid"},
}
_RESTORE = (
    {"name": "kind", "in": "path", "required": True, "schema": {"type": "string", "maxLength": 50}},
    {"name": "record_id", "in": "path", "required": True, "schema": _ID},
)
_ERROR = {
    "type": "object",
    "properties": {"code": {"type": "string"}, "params": {"type": "object", "additionalProperties": True}, "detail": {}},
    "required": ["code", "params", "detail"],
}
_ERRORS = {
    "401": "Invalid session",
    "404": "Space or record not found",
    "409": "An applied write has no stored response",
    "422": "Invalid input",
    "503": "Account service unavailable",
}
_OPERATIONS = {
    ("/api/household-settings", "get"): (_SPACE,),
    ("/api/household-settings", "patch"): (_SPACE, _KEY),
    ("/api/activity", "get"): (_SPACE,),
    ("/api/trash", "get"): (_SPACE,),
    ("/api/trash/{kind}/{record_id}/restore", "post"): (*_RESTORE, _SPACE, _KEY),
}


def configure_household_openapi(app: FastAPI) -> None:
    generate = app.openapi

    def openapi():
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = generate()
        schema["components"]["schemas"]["Error"] = _ERROR
        for (path, method), parameters in _OPERATIONS.items():
            operation = schema["paths"][path][method]
            custom = {(item["name"], item["in"]) for item in parameters}
            operation["parameters"] = [
                item for item in operation.get("parameters", []) if (item["name"], item["in"]) not in custom
            ] + list(parameters)
            operation["responses"].update({
                status: {
                    "description": description,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
                }
                for status, description in _ERRORS.items() if status != "409" or method != "get"
            })
        return schema

    app.openapi = openapi
