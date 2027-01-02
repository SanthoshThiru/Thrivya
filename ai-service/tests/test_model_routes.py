
"""Regression tests for model registry route registration.

The list and validation operations are separate paths:
GET  /v1/models
POST /v1/models/validate-active
"""


def test_model_registry_routes_are_registered():
    from main import app

    paths = app.openapi()["paths"]

    model_path = paths.get("/v1/models")
    assert model_path is not None, "GET /v1/models is not registered"
    assert "get" in model_path, "GET /v1/models is not registered"

    validation_path = paths.get("/v1/models/validate-active")
    assert validation_path is not None, (
        "POST /v1/models/validate-active is not registered"
    )
    assert "post" in validation_path, (
        "POST /v1/models/validate-active is not registered"
    )
