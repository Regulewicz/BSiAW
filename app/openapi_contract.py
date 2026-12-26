from fastapi.openapi.utils import get_openapi
from fastapi import FastAPI
from pydantic import BaseModel

from app import schemas
from app.api_models import ErrorResponse, REQUEST_MODELS

REQUEST_MODEL_TYPES: dict[str, type[BaseModel]] = {
    model.__name__: model
    for model in (
        schemas.RegisterInput,
        schemas.LoginInput,
        schemas.PasswordChangeInput,
        schemas.EmailChangeInput,
        schemas.BetInput,
        schemas.StrategyInput,
        schemas.StrategyUpdateInput,
        schemas.PublicStrategyCopyInput,
        schemas.MessageInput,
    )
}

AUTHENTICATED_OPERATIONS = {
    ("/api/auth/logout", "post"),
    ("/api/auth/password", "post"),
    ("/api/auth/email", "post"),
    ("/api/auth/me", "get"),
    ("/api/me", "get"),
    ("/api/bets", "post"),
    ("/api/bets/me", "get"),
    ("/api/bonus", "post"),
    ("/api/messages", "get"),
    ("/api/messages", "post"),
    ("/api/messages/{message_id}", "patch"),
    ("/api/messages/{message_id}", "delete"),
    ("/api/chat/messages", "get"),
    ("/api/chat/messages", "post"),
    ("/api/chat/messages/{message_id}", "patch"),
    ("/api/chat/messages/{message_id}", "delete"),
    ("/api/rankings/balance", "get"),
    ("/api/rankings/wins", "get"),
    ("/api/strategies", "get"),
    ("/api/strategies", "post"),
    ("/api/strategies/{strategy_id}", "get"),
    ("/api/strategies/{strategy_id}", "put"),
    ("/api/strategies/{strategy_id}", "delete"),
    ("/api/strategies/{strategy_id}/play", "post"),
    ("/api/strategies/public", "get"),
    ("/api/strategies/public/{strategy_id}", "get"),
    ("/api/strategies/public/{strategy_id}/copy", "post"),
}

ERRORS_BY_OPERATION = {
    ("/api/auth/register", "post"): (409,),
    ("/api/auth/login", "post"): (401, 429),
    ("/api/auth/password", "post"): (400,),
    ("/api/auth/email", "post"): (400, 409),
    ("/api/bets", "post"): (400, 409),
    ("/api/bonus", "post"): (400, 409),
    ("/api/messages/{message_id}", "patch"): (403, 404),
    ("/api/messages/{message_id}", "delete"): (403, 404),
    ("/api/chat/messages/{message_id}", "patch"): (403, 404),
    ("/api/chat/messages/{message_id}", "delete"): (403, 404),
    ("/api/strategies", "post"): (409,),
    ("/api/strategies/{strategy_id}", "get"): (404,),
    ("/api/strategies/{strategy_id}", "put"): (404, 409),
    ("/api/strategies/{strategy_id}", "delete"): (404,),
    ("/api/strategies/{strategy_id}/play", "post"): (400, 404, 409),
    ("/api/strategies/public/{strategy_id}", "get"): (404,),
    ("/api/strategies/public/{strategy_id}/copy", "post"): (404, 409),
    ("/api/profile/{username}", "get"): (404,),
    ("/api/round", "get"): (503,),
}


def _add_request_schema(
    operation: dict[str, object],
    model: type[BaseModel],
) -> dict[str, object]:
    """Dodaje schemat JSON/formularza do operacji i zwraca zależne modele."""
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    definitions = schema.pop("$defs", {})
    operation["requestBody"] = {
        "required": model.__name__ != "PublicStrategyCopyInput",
        "content": {
            "application/json": {"schema": schema},
            "application/x-www-form-urlencoded": {"schema": schema},
        },
    }
    return definitions


def install_frontend_openapi(app: FastAPI) -> None:
    """Rozszerza OpenAPI o cookie, request bodies, CSRF i typowe błędy API."""
    def custom_openapi() -> dict[str, object]:
        """Buduje i buforuje schemat kontraktu dla interfejsu frontendowego."""
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        definitions: dict[str, object] = {}
        for (path, method), model_name in REQUEST_MODELS.items():
            operation = schema.get("paths", {}).get(path, {}).get(method)
            model = REQUEST_MODEL_TYPES[model_name]
            if operation is not None:
                definitions.update(_add_request_schema(operation, model))
        components.update(definitions)

        schema["components"].setdefault("securitySchemes", {})[
            "SessionCookie"
        ] = {
            "type": "apiKey",
            "in": "cookie",
            "name": "ruletka_session",
            "description": "Authenticated session cookie.",
        }
        for path, path_item in schema.get("paths", {}).items():
            for method, operation in path_item.items():
                if method not in {"get", "post", "put", "patch", "delete"}:
                    continue
                if path.startswith("/api/"):
                    operation["responses"].setdefault(
                        "422",
                        {
                            "description": "Invalid request.",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                                }
                            },
                        },
                    )
                    operation["responses"].setdefault(
                        "500",
                        {
                            "description": "Unexpected server error.",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                                }
                            },
                        },
                    )
                    if (path, method) in AUTHENTICATED_OPERATIONS or (
                        401 in ERRORS_BY_OPERATION.get((path, method), ())
                    ):
                        operation["responses"].setdefault(
                            "401",
                            {
                                "description": "Authentication required or credentials rejected.",
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                                    }
                                },
                            },
                        )
                if (path, method) in AUTHENTICATED_OPERATIONS:
                    operation["security"] = [{"SessionCookie": []}]
                if method in {"post", "put", "patch", "delete"} and path.startswith(
                    "/api/"
                ):
                    operation["responses"].setdefault(
                        "403",
                        {
                            "description": "CSRF token missing or invalid.",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                                }
                            },
                        },
                    )
                    operation.setdefault("parameters", []).append(
                        {
                            "name": "X-CSRF-Token",
                            "in": "header",
                            "required": True,
                            "description": (
                                "CSRF token from GET /csrf; required for every "
                                "state-changing HTTP request."
                            ),
                            "schema": {"type": "string"},
                        }
                    )
                for status_code in ERRORS_BY_OPERATION.get((path, method), ()):
                    operation["responses"].setdefault(
                        str(status_code),
                        {
                            "description": "Request was rejected.",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                                }
                            },
                        },
                    )

        error_schema = ErrorResponse.model_json_schema()
        components["ErrorResponse"] = error_schema
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
