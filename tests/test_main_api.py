import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_home():
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"message": "Welcome to AstroAlert!"}


def test_health_check():
    # folosit de monitorizarea din Azure (availability test pe /health)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy",
                               "application": "AstroAlert",
                               "version": "0.1.0"}


@pytest.mark.parametrize("method, path", [("GET", "/events"),
                                          ("GET", "/events/NEO-001"),
                                          ("POST", "/alerts")])
def test_placeholder_endpoints_are_removed(method, path):
    response = client.request(method, path)

    assert response.status_code == 404
