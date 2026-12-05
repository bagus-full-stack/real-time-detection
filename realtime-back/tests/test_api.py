import io
import os
import zipfile

import pytest
from fastapi.testclient import TestClient

from api import deps, main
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
    assert client.get("/health").status_code == 200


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
    r = client.put("/settings", json={"model": "yolo26n-pose.pt", "blur_captures": True}, headers=H)
    assert r.json()["settings"]["model"] == "yolo26n-pose.pt" and r.json()["settings"]["blur_captures"] is True


def test_faces_crud_and_traversal(client):
    open(os.path.join(client.det.faces_folder, "Bob.jpg"), "wb").write(b"x")
    assert client.get("/faces", headers=H).json() == ["Bob"]
    assert client.patch("/faces/Bob", json={"name": "Zoe"}, headers=H).json() == {"name": "Zoe"}
    assert client.get("/faces/..%2Fmain/image", headers=H).status_code in (404, 422)
    assert client.delete("/faces/Zoe", headers=H).status_code == 204
    assert client.delete("/faces/Zoe", headers=H).status_code == 404


def test_several_photos_per_person(client):
    f = client.det.faces_folder
    for n in ("Bob.jpg", "Bob__2.jpg", "Eve.jpg"):
        open(os.path.join(f, n), "wb").write(b"x")
    assert client.get("/faces", headers=H).json() == ["Bob", "Eve"]  # une entrée par personne
    assert client.patch("/faces/Bob", json={"name": "Zed"}, headers=H).status_code == 200
    assert sorted(os.listdir(f)) == ["Eve.jpg", "Zed.jpg", "Zed__2.jpg"]
    assert client.patch("/faces/Zed", json={"name": "Eve"}, headers=H).status_code == 409


def test_export_and_erase_person(client):
    d = client.det
    open(os.path.join(d.faces_folder, "Bob.jpg"), "wb").write(b"face")
    open(os.path.join(d.logs_img_folder, "20260101_120000_Bob.jpg"), "wb").write(b"cap")
    open(os.path.join(d.logs_img_folder, "20260101_120001_Eve.jpg"), "wb").write(b"cap")
    d.db.add_log("2026-01-01", "12:00:00", "Bob", "", "20260101_120000_Bob.jpg")
    d.db.add_log("2026-01-01", "12:00:01", "Eve", "", "20260101_120001_Eve.jpg")

    z = zipfile.ZipFile(io.BytesIO(client.get("/faces/Bob/export", headers=H).content))
    assert sorted(z.namelist()) == ["captures/20260101_120000_Bob.jpg", "historique.csv", "photos/Bob.jpg"]
    assert "Bob" in z.read("historique.csv").decode() and "Eve" not in z.read("historique.csv").decode()

    assert client.delete("/faces/Bob", headers=H).status_code == 204
    assert not os.path.exists(os.path.join(d.logs_img_folder, "20260101_120000_Bob.jpg"))
    assert os.path.exists(os.path.join(d.logs_img_folder, "20260101_120001_Eve.jpg"))  # les autres restent
    assert [r["Nom"] for r in d.db.list_logs(10, 0)["items"]] == ["Eve"]
    assert client.get("/faces/..%2Fx/export", headers=H).status_code in (404, 422)


def test_capture_requires_running_camera(client):
    assert client.post("/faces/capture", json={"name": "Bob"}, headers=H).status_code == 409


def test_logs_and_capture_filename_validation(client):
    assert client.get("/logs", headers=H).json() == {"total": 0, "items": []}
    assert client.get("/logs/captures/..%2Fx.jpg", headers=H).status_code in (404, 422)
    assert client.get("/logs/captures/20260101_120000_Bob.jpg", headers=H).status_code == 404


def test_stats(client):
    for row in (("2026-01-01", "09:10:00", "Bob"), ("2026-01-01", "09:50:00", "Bob"), ("2026-01-02", "17:00:00", "Eve")):
        client.det.db.add_log(*row, "", "x.jpg")
    r = client.get("/stats", headers=H).json()
    assert r["total"] == 3 and r["by_hour"][9] == 2 and r["by_hour"][17] == 1
    assert r["by_day"] == {"2026-01-01": 2, "2026-01-02": 1} and r["by_name"]["Bob"] == 2


def test_areas_validation_and_persistence(client, tmp_path):
    zone = {"name": "porte", "rect": [0.1, 0.1, 0.6, 0.6]}
    for bad in ([0.5, 0.5, 0.2, 0.9], [0, 0, 2, 1], [0, 0, 1]):
        assert client.put("/areas", json={"zones": [{"name": "x", "rect": bad}]}, headers=H).status_code == 422
    assert client.put("/areas", json={"zones": [zone, {**zone, "name": "PORTE"}]}, headers=H).status_code == 422  # nom en double
    assert client.put("/areas", json={"lines": [{"name": "l", "a": [0.5, 0.5], "b": [0.5, 0.51]}]}, headers=H).status_code == 422  # trop courte
    assert client.put("/areas", json={"zones": [zone] * 6}, headers=H).status_code == 422
    line = {"name": "entree", "a": [0.5, 0], "b": [0.5, 1]}
    s = client.put("/areas", json={"zones": [zone], "lines": [line]}, headers=H).json()["settings"]
    assert s["zones"] == [zone] and s["lines"] == [line]
    assert Detector(str(tmp_path)).zones == [zone]  # relu depuis la base après un redémarrage
    assert client.put("/areas", json={}, headers=H).json()["settings"]["zones"] == []


def test_logs_filter_by_name_zone_and_date(client):
    db = client.det.db
    db.add_log("2026-01-01", "09:00:00", "Bob", "", "a.jpg")
    db.add_log("2026-01-02", "09:00:00", "Zone (entrée)", "Porte 100%", "b.jpg")
    db.add_log("2026-01-02", "10:00:00", "Eve", "", "c.jpg")
    def get(**p):
        return client.get("/logs", params=p, headers=H).json()
    assert get()["total"] == 3
    assert [r["Nom"] for r in get(q="bo")["items"]] == ["Bob"]
    assert [r["Nom"] for r in get(q="porte")["items"]] == ["Zone (entrée)"]  # cherche aussi dans le détail
    assert get(date="2026-01-02")["total"] == 2
    assert get(q="e", date="2026-01-02")["total"] == 2 and get(q="_")["total"] == 0  # _ n'est pas un joker
    assert client.get("/logs", params={"date": "hier"}, headers=H).status_code == 422


def test_retention_is_validated_and_persisted(client, tmp_path):
    assert client.put("/retention", json={"days": 0}, headers=H).status_code == 422
    assert client.put("/retention", json={"days": 7}, headers=H).json() == {"retention_days": 7}
    assert Detector(str(tmp_path)).retention_days == 7  # relu depuis la base


def test_cameras_list_hides_urls(client, monkeypatch):
    monkeypatch.setitem(main.CAMERAS, "entree", "rtsp://user:secret@10.0.0.5/s")
    r = client.get("/cameras", headers=H)
    assert r.json() == ["entree"] and "secret" not in r.text


def test_unknown_camera_is_404(client):
    app.dependency_overrides.clear()  # vraie résolution de get_detector
    assert client.get("/status?cam=nope", headers=H).status_code == 404


def test_second_session_refused(client):
    client.det._active = True
    assert client.post("/camera/start", json={"consent": True}, headers=H).status_code == 409


def test_session_cap(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_ACTIVE", 0)
    assert client.post("/camera/start", json={"consent": True}, headers=H).status_code == 503


def test_frame_not_rate_limited_at_10_per_second(client):
    client.det._active = True
    codes = {client.post("/frame", content=b"x" * 2_000_001, headers=H).status_code for _ in range(400)}
    assert codes == {413}  # 400 requêtes en moins d'une minute : jamais de 429


def test_frame_garbage_is_422_and_real_jpeg_is_annotated(client):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2/ultralytics réels requis")
    import cv2
    import numpy as np
    client.det.start()  # vrai modèle, téléchargé dans tmp_path/models
    assert client.post("/frame", content=b"pas une image", headers=H).status_code == 422
    _, jpg = cv2.imencode(".jpg", np.zeros((120, 160, 3), np.uint8))
    r = client.post("/frame", content=jpg.tobytes(), headers=H)
    assert r.status_code == 200 and r.content[:2] == bytes([255, 216])  # signature JPEG
    client.det.stop()


def test_recognition_settings_validation(client):
    assert client.put("/settings", json={"face_model": "evil"}, headers=H).status_code == 422
    assert client.put("/settings", json={"face_threshold": 5}, headers=H).status_code == 422
    r = client.put("/settings", json={"face_threshold": 0.25, "anti_spoofing": True, "keep_unknowns": True}, headers=H)
    s = r.json()["settings"]
    assert s["face_threshold"] == 0.25 and s["anti_spoofing"] is True and s["keep_unknowns"] is True


def test_unknowns_name_and_delete(client):
    d = client.det
    os.makedirs(d.unknown_folder)
    for n in ("1700000000001.jpg", "1700000000002.jpg"):
        open(os.path.join(d.unknown_folder, n), "wb").write(b"x")
    assert client.get("/unknowns", headers=H).json() == ["1700000000002.jpg", "1700000000001.jpg"]  # récents d'abord
    assert client.get("/unknowns/..%2Fx/image", headers=H).status_code in (404, 422)
    assert client.get("/unknowns/9999999999999.jpg/image", headers=H).status_code == 404
    assert client.post("/unknowns/1700000000001.jpg/name", json={"name": "Bob"}, headers=H).status_code == 204
    assert client.post("/unknowns/1700000000002.jpg/name", json={"name": "Bob"}, headers=H).status_code == 204
    assert client.get("/faces", headers=H).json() == ["Bob"]  # 2 photos, 1 personne
    assert sorted(os.listdir(d.faces_folder)) == ["Bob.jpg", "Bob__2.jpg"] and client.get("/unknowns", headers=H).json() == []
    assert client.delete("/unknowns/1700000000001.jpg", headers=H).status_code == 404


def test_watch_endpoints(client):
    open(os.path.join(client.det.faces_folder, "Bob.jpg"), "wb").write(b"x")
    assert client.put("/faces/Bob/watch", json={"watch": True}, headers=H).json() == ["bob"]
    assert client.get("/watchlist", headers=H).json() == ["bob"]
    assert client.put("/faces/Zoe/watch", json={"watch": True}, headers=H).status_code == 404
    assert client.put("/faces/Bob/watch", json={"watch": False}, headers=H).json() == []


def test_presence_first_and_last_seen(client):
    for heure, nom in (("09:10:00", "Bob"), ("17:40:00", "Bob"), ("12:00:00", "Inconnu"), ("12:01:00", "Zone (entrée)")):
        client.det.db.add_log("2026-01-01", heure, nom, "", "x.jpg")
    assert client.get("/presence", headers=H).json() == [
        {"date": "2026-01-01", "nom": "Bob", "arrivee": "09:10:00", "depart": "17:40:00"}]


def test_shared_settings_reach_every_detector(client, tmp_path, monkeypatch):
    """Webcam et caméra IP partagent galerie et réglages : un changement est vu par les deux."""
    other = Detector(str(tmp_path))
    monkeypatch.setattr(main, "_detectors", {"": client.det, "entree": other})
    open(os.path.join(client.det.faces_folder, "Bob.jpg"), "wb").write(b"x")
    client.put("/retention", json={"days": 9}, headers=H)
    client.put("/faces/Bob/watch", json={"watch": True}, headers=H)
    client.put("/settings", json={"blur_captures": True, "face_threshold": 0.2}, headers=H)
    assert (other.retention_days, other.watchlist, other.blur_captures, other.face_threshold) == (9, {"bob"}, True, 0.2)


def test_concurrent_starts_respect_max_active(client, monkeypatch):
    """Tout démarrer envoie N requêtes à la fois : la limite ne doit pas être dépassée."""
    import threading
    import time
    from api import main
    monkeypatch.setattr(main, "MAX_ACTIVE", 1)
    det = client.det
    monkeypatch.setattr(type(det), "start", lambda self, url=None: (time.sleep(0.2), setattr(self, "_active", True)))
    codes = []
    def go():
        codes.append(client.post("/camera/start", json={"consent": True}, headers=H).status_code)
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 409, 409, 409]  # une seule session démarre
