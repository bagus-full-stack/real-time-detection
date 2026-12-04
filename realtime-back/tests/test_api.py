import os

import pytest
from fastapi.testclient import TestClient

from api import deps
from api.main import app, get_detector
from core.detector import Detector

H = {"X-API-Key": "secret"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(deps, "API_KEY", "secret")
    det = Detector(str(tmp_path))
    app.dependency_overrides[get_detector] = lambda: det
    c = TestClient(app)
    c.det = det
    yield c
    app.dependency_overrides.clear()


def test_health_is_public(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_auth_required(client):
    assert client.get("/status").status_code == 403
    assert client.get("/status", headers={"X-API-Key": "bad"}).status_code == 403
    assert client.get("/status", headers=H).status_code == 200


def test_frame_needs_auth_and_running_session(client):
    assert client.post("/frame", content=b"x").status_code == 403
    assert client.post("/frame", content=b"x", headers=H).status_code == 409  # session arrêtée
    client.det._active = True
    assert client.post("/frame", content=b"x" * 2_000_001, headers=H).status_code == 413


def test_start_requires_consent(client):
    assert client.post("/camera/start", json={"consent": False}, headers=H).status_code == 400
    assert client.post("/camera/start", json={}, headers=H).status_code == 422


def test_settings_validation(client):
    assert client.put("/settings", json={"model": "evil.pt"}, headers=H).status_code == 422
    r = client.put("/settings", json={"model": "yolo11n-pose.pt"}, headers=H)
    assert r.json()["settings"]["model"] == "yolo11n-pose.pt"


def test_faces_crud_and_traversal(client):
    open(os.path.join(client.det.faces_folder, "Bob.jpg"), "wb").write(b"x")
    assert client.get("/faces", headers=H).json() == ["Bob"]
    assert client.patch("/faces/Bob", json={"name": "Zoe"}, headers=H).json() == {"name": "Zoe"}
    assert client.get("/faces/..%2Fmain/image", headers=H).status_code in (404, 422)
    assert client.delete("/faces/Zoe", headers=H).status_code == 204
    assert client.delete("/faces/Zoe", headers=H).status_code == 404


def test_capture_requires_running_camera(client):
    assert client.post("/faces/capture", json={"name": "Bob"}, headers=H).status_code == 409


def test_logs_and_capture_filename_validation(client):
    assert client.get("/logs", headers=H).json() == {"total": 0, "items": []}
    assert client.get("/logs/captures/..%2Fx.jpg", headers=H).status_code in (404, 422)
    assert client.get("/logs/captures/20260101_120000_Bob.jpg", headers=H).status_code == 404
