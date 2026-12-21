from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz_returns_ok():
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_home_page_shows_product_name():
    response = client.get("/")

    assert response.status_code == 200
    assert "NDR Rescue" in response.text
