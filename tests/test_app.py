from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz_returns_ok():
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_the_front_door_leads_to_a_sign_in_page_that_says_what_this_is():
    response = client.get("/")

    assert response.status_code == 200 and response.url.path == "/sign-in"
    assert "NDR Rescue" in response.text
