"""
RideFlow — Foundation endpoint tests

Tests the root (/) and health (/api/v1/health) endpoints.

We use FastAPI's TestClient (backed by httpx) which runs the app
synchronously in-process — no running server required.

Convention:
  - Each test function is a plain `def` (not async) because TestClient
    is synchronous.  When we need async tests (e.g., async DB fixtures)
    we'll add pytest-anyio in a later milestone.
"""

import pytest
from starlette.testclient import TestClient

from app.main import app

# ---------------------------------------------------------------------------
# Shared client fixture — creates the client once per test module.
#
# We use starlette.testclient.TestClient (not fastapi's re-export) with
# raise_server_exceptions=True so test failures surface clearly.
# The `with` block triggers app lifespan (startup/shutdown) events.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def client():
    """Provide a synchronous TestClient for the FastAPI app."""
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# Root endpoint
# ---------------------------------------------------------------------------
class TestRootEndpoint:
    def test_root_returns_200(self, client: TestClient):
        """GET / should return HTTP 200."""
        response = client.get("/")
        assert response.status_code == 200

    def test_root_response_shape(self, client: TestClient):
        """GET / should return expected JSON keys."""
        body = client.get("/").json()
        assert "service" in body
        assert "version" in body
        assert "status" in body
        assert "docs" in body

    def test_root_service_name(self, client: TestClient):
        """GET / should identify the service as RideFlow API."""
        body = client.get("/").json()
        assert body["service"] == "RideFlow API"

    def test_root_status_online(self, client: TestClient):
        """GET / should report status=online."""
        body = client.get("/").json()
        assert body["status"] == "online"

    def test_root_docs_link(self, client: TestClient):
        """GET / should include /docs link."""
        body = client.get("/").json()
        assert body["docs"] == "/docs"


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------
class TestHealthEndpoint:
    def test_health_returns_200(self, client: TestClient):
        """GET /api/v1/health should return HTTP 200."""
        response = client.get("/api/v1/health")
        assert response.status_code == 200

    def test_health_response_shape(self, client: TestClient):
        """GET /api/v1/health should return status, version, environment."""
        body = client.get("/api/v1/health").json()
        assert "status" in body
        assert "version" in body
        assert "environment" in body

    def test_health_status_healthy(self, client: TestClient):
        """GET /api/v1/health should report status=healthy."""
        body = client.get("/api/v1/health").json()
        assert body["status"] == "healthy"

    def test_health_version(self, client: TestClient):
        """GET /api/v1/health should return a non-empty version string."""
        body = client.get("/api/v1/health").json()
        assert body["version"] == "0.1.0"

    def test_health_content_type_json(self, client: TestClient):
        """GET /api/v1/health should return Content-Type: application/json."""
        response = client.get("/api/v1/health")
        assert "application/json" in response.headers.get("content-type", "")
