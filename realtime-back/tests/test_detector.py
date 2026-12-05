import os
import threading
import time

import numpy as np
import pytest

from core import faces
from core.detector import Detector


class Box:
    xyxy = [[0, 0, 10, 10]]


def touch(path, age_days):
    open(path, "w").close()
    old = time.time() - age_days * 86400
    os.utime(path, (old, old))


@pytest.fixture
def det(tmp_path):
    return Detector(str(tmp_path))


def test_clean_name():
    assert faces.clean_name("Bob/../x") == "Bobx"
    assert faces.clean_name("../..") == ""


def test_purge_only_old_own_files(det, tmp_path):
    old = os.path.join(det.logs_img_folder, "20200101_120000_Bob.jpg")
    new = os.path.join(det.logs_img_folder, "29990101_120000_Bob.jpg")
    foreign = os.path.join(det.logs_folder, "autre.jpg")  # pas à nous : jamais supprimé
    touch(old, 400); touch(new, 1); touch(foreign, 400)
    det.purge_old_logs()
    assert not os.path.exists(old) and os.path.exists(new) and os.path.exists(foreign)


def test_purge_deletes_old_log_rows_only(det):
    import datetime
    old = (datetime.date.today() - datetime.timedelta(days=det.retention_days + 5)).isoformat()
    det.db.add_log(old, "10:00:00", "Bob", "", "a.jpg")
    det.db.add_log(datetime.date.today().isoformat(), "10:00:00", "Eve", "", "b.jpg")
    det.purge_old_logs()
    assert [r["Nom"] for r in det.db.list_logs(10, 0)["items"]] == ["Eve"]


def test_two_detectors_write_the_same_db_concurrently(det, tmp_path):
    import threading
    other = Detector(str(tmp_path))
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    for d_ in (det, other):
        d_.log_cooldown = 0

    def burst(d_, tag):
        for i in range(50):
            d_.check_and_log(frame, Box(), f"{tag}{i}")
    ts = [threading.Thread(target=burst, args=(d_, t)) for d_, t in ((det, "a"), (other, "b"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert det.db.list_logs(1, 0)["total"] == 100


def test_cooldown_logs_once(det):
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    for name in ("Bob", "Bob", "Alice"):
        det.check_and_log(frame, Box(), name)
    assert det.db.list_logs(10, 0)["total"] == 2  # Bob (une seule fois) + Alice


def test_stale_result_discarded_after_reset(det):
    det.pending_ids.add(1)
    det.reset_memory()  # la base change pendant l'analyse
    det.process_new_face(np.zeros((5, 5, 3), dtype=np.uint8), 1, 0)
    assert det.known_names == {} and 1 not in det.pending_ids


def test_faces_path_traversal_refused(det):
    for bad in ("../x", "a/b", "..", ""):
        with pytest.raises(ValueError):
            faces.face_path(det.faces_folder, bad)


def test_rename_collision(det):
    touch(os.path.join(det.faces_folder, "Bob.jpg"), 0)
    touch(os.path.join(det.faces_folder, "Eve.jpg"), 0)
    with pytest.raises(FileExistsError):
        faces.rename_face(det.faces_folder, "Bob", "Eve")
    assert faces.rename_face(det.faces_folder, "Bob", "Zoe") == "Zoe"
    assert faces.list_faces(det.faces_folder) == ["Eve", "Zoe"]


def test_pending_capture_cleared_on_stop(det):
    det.request_capture("Bob")
    assert det.pending_capture_name == "Bob" and det.pending_capture_until > time.time()
    det.stop()
    assert det.pending_capture_name is None


# ── fonctions : alertes, zone, floutage, plusieurs photos ───────────────

class FakeBox:
    def __init__(self, tid, cx, cy):
        self.cls, self.id = [0], [tid]
        self.xyxy = [[cx - 10, cy - 10, cx + 10, cy + 10]]


class FakeResult:
    keypoints = None

    def __init__(self, frame, boxes):
        self.boxes, self._frame = boxes, frame

    def plot(self):
        return self._frame.copy()


class FakeModel:
    names = {0: "person"}

    def __init__(self):
        self.boxes = []

    def track(self, frame, **kw):
        return [FakeResult(frame, self.boxes)]


def test_alert_only_for_unknown_and_zone(det, monkeypatch):
    import threading
    from core import detector
    sent, got = [], threading.Event()
    monkeypatch.setattr(detector, "ALERT_WEBHOOK_URL", "https://hook.example/x")
    monkeypatch.setattr(detector.urllib.request, "urlopen",
                        lambda req, timeout: (sent.append(req.data), got.set(), io_closer())[2])
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    det.check_and_log(frame, Box(), "Bob")  # connu : pas d'alerte
    det.check_and_log(frame, Box(), "Inconnu")
    assert got.wait(3) and len(sent) == 1 and b"Inconnu" in sent[0]


def io_closer():
    class C:
        def close(self):
            pass
    return C()


def test_alert_ignored_without_https_url(det, monkeypatch):
    from core import detector
    monkeypatch.setattr(detector, "ALERT_WEBHOOK_URL", "file:///etc/passwd")
    monkeypatch.setattr(detector.urllib.request, "urlopen", lambda *a, **k: pytest.fail("ne doit pas partir"))
    det.send_alert("Inconnu", __import__("datetime").datetime.now())


def test_zone_counts_entries_once_per_person(det):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    det.model = FakeModel()
    det.set_areas([{"name": "porte", "rect": [0, 0, 0.6, 0.6]}, {"name": "fond", "rect": [0.7, 0.7, 1, 1]}], [])
    det.model.boxes = [FakeBox(1, 30, 30)]
    det.process_image(frame)
    det.process_image(frame)  # même personne, toujours dedans : une seule entrée
    assert det.zone_entries == {"porte": 1, "fond": 0} and det.stats["Zone porte · présents"] == 1
    det.model.boxes = [FakeBox(1, 90, 90)]  # sort de « porte », entre dans « fond » : cooldown séparé par zone
    det.process_image(frame)
    assert det.stats["Zone porte · présents"] == 0 and det.zone_entries["fond"] == 1
    det.model.boxes = [FakeBox(1, 30, 30)]  # revient
    det.process_image(frame)
    assert det.zone_entries["porte"] == 2
    logs = det.db.list_logs(10, 0)["items"]
    assert {r["Details"] for r in logs if r["Nom"] == "Zone (entrée)"} == {"porte", "fond"}


def test_line_counts_each_way_and_ignores_jitter(det, monkeypatch):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    from core import detector
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    det.model = FakeModel()
    det.set_areas([], [{"name": "porte", "a": [0.5, 0], "b": [0.5, 1]}])  # verticale, de haut en bas
    def move(x):
        det.model.boxes = [FakeBox(1, x, 50)]
        det.process_image(frame)
    move(20); move(80)  # gauche -> droite
    assert det.line_counts["porte"] == [0, 1] and det.stats["Ligne porte · sorties"] == 1
    move(20)  # retour immédiat : c'est le cadre qui tremble, pas une 2e personne
    assert det.line_counts["porte"] == [0, 1]
    monkeypatch.setattr(detector, "LINE_GUARD", 0)
    move(80); move(20)  # sans garde : droite -> gauche = une entrée
    assert det.line_counts["porte"][0] == 1
    names = [r["Nom"] for r in det.db.list_logs(10, 0)["items"]]
    assert "Passage (entrée)" in names and "Passage (sortie)" in names  # chaque passage est journalisé, sans cooldown


def test_passages_do_not_alert_and_are_not_people(det, monkeypatch):
    from core import detector
    monkeypatch.setattr(detector, "ALERT_WEBHOOK_URL", "https://hook.example/x")
    monkeypatch.setattr(detector.urllib.request, "urlopen", lambda *a, **k: pytest.fail("un passage n'alerte pas"))
    det.check_and_log(np.zeros((20, 20, 3), dtype=np.uint8), Box(), "Passage (entrée)", "porte", cooldown=False)
    from core import stats
    assert stats.presence(det.db) == []  # pas une personne


def test_blur_hides_head_without_touching_frame(det):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    import cv2
    frame = np.random.randint(0, 255, (90, 90, 3), np.uint8)
    before = frame.copy()
    det.blur_captures = True
    det.check_and_log(frame, Box(), "Bob")
    assert (frame == before).all()  # l'image en cours n'est pas modifiée
    saved = cv2.imread(os.path.join(det.logs_img_folder, os.listdir(det.logs_img_folder)[0]))
    assert saved[:3].std() < frame[:3].std()  # le haut est flouté


def test_next_photo_path_adds_numbered_photos(tmp_path):
    f = str(tmp_path)
    paths = []
    for _ in range(3):
        paths.append(os.path.basename(faces.next_photo_path(f, "Bob")))
        open(os.path.join(f, paths[-1]), "w").close()
    assert paths == ["Bob.jpg", "Bob__2.jpg", "Bob__3.jpg"]
    assert faces.clean_name("a__b") == "a_b"  # '__' reste réservé aux numéros de photos


def test_ip_camera_loop_produces_frames_and_stops(det, monkeypatch):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    from core import detector

    class FakeCap:
        def __init__(self, url):
            self.url = url

        def set(self, *a):
            pass

        def isOpened(self):
            return True

        def read(self):
            return True, np.zeros((60, 80, 3), np.uint8)

        def release(self):
            pass

    monkeypatch.setattr(detector.cv2, "VideoCapture", FakeCap)
    monkeypatch.setattr(det, "load_model", lambda name: FakeModel())
    det.start("rtsp://fake/stream")
    for _ in range(50):
        if det.latest_jpeg:
            break
        time.sleep(0.1)
    assert det.latest_jpeg and det.running
    det.stop()
    det._thread.join(3)
    assert not det._thread.is_alive() and det.latest_jpeg is None


def test_ip_camera_unreachable_sets_message(det, monkeypatch):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    from core import detector

    class DeadCap:
        def __init__(self, url): pass
        def set(self, *a): pass
        def isOpened(self): return False
        def release(self): pass

    monkeypatch.setattr(detector.cv2, "VideoCapture", DeadCap)
    monkeypatch.setattr(det, "load_model", lambda name: FakeModel())
    det.start("rtsp://fake")
    det._thread.join(3)
    assert not det.running and "injoignable" in det.message


def test_ip_camera_reconnects_after_stream_loss(det, monkeypatch):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    from core import detector
    opened = []

    class FlakyCap:
        def __init__(self, url):
            opened.append(self)
            self.first = len(opened) == 1

        def set(self, *a): pass
        def isOpened(self): return True
        def read(self): return (False, None) if self.first else (True, np.zeros((60, 80, 3), np.uint8))
        def release(self): pass

    monkeypatch.setattr(detector.cv2, "VideoCapture", FlakyCap)
    monkeypatch.setattr(detector, "RECONNECT_DELAY", 0.05)
    monkeypatch.setattr(detector, "LOST_AFTER_FAILS", 2)
    monkeypatch.setattr(det, "load_model", lambda name: FakeModel())
    det.start("rtsp://fake")
    for _ in range(80):
        if det.latest_jpeg:
            break
        time.sleep(0.1)
    assert len(opened) >= 2 and det.latest_jpeg and det.running  # 1re connexion perdue, 2e OK
    det.stop()


def test_concurrent_start_loads_model_once(det, monkeypatch):
    calls = []

    def load(name):
        calls.append(1)
        time.sleep(0.1)
        return FakeModel()

    monkeypatch.setattr(det, "load_model", load)
    threads = [threading.Thread(target=det.start) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(calls) == 1
    det.stop()


def test_old_track_ids_are_forgotten(det):
    now = time.time()
    det.last_check = {1: now - 99999, 2: now}
    det.votes, det.scores, det.known_names = {1: [], 2: []}, {1: 5, 2: 6}, {1: "A", 2: "B"}
    det.unknown_saved = {1}
    det.prune_tracks()
    assert list(det.last_check) == [2] and list(det.votes) == [2] and det.known_names == {2: "B"} and not det.unknown_saved


def test_failed_settings_write_does_not_block_the_next(det):
    with pytest.raises(TypeError):
        det.db.save_settings({"a": object()})  # non sérialisable : échec en pleine transaction
    det.db.save_settings({"a": 1})
    assert det.db.all_settings()["a"] == 1


# ── reconnaissance : vote, score, usurpation, qualité, inconnus, surveillance ──

class _EmptyDF:
    empty = True


class _DF:
    empty = False

    def __init__(self, identity, distance):
        self.iloc = [{"identity": identity, "distance": distance}]


def _fake_deepface(monkeypatch, results):
    """results : suite de (nom, distance) | None (personne inconnue) | Exception."""
    from core import detector
    it = iter(results)

    class DF:
        @staticmethod
        def find(**kw):
            r = next(it)
            if isinstance(r, Exception):
                raise r
            return [_EmptyDF()] if r is None else [_DF(f"/db/{r[0]}.jpg", r[1])]

        @staticmethod
        def extract_faces(**kw):
            return [1]
    monkeypatch.setattr(detector, "DeepFace", DF)


def _vote(det, n=1):
    for _ in range(n):
        det.process_new_face(np.zeros((20, 20, 3), np.uint8), 1, det.generation)


@pytest.fixture
def det_bob(det):
    open(os.path.join(det.faces_folder, "Bob.jpg"), "wb").write(b"x")  # galerie non vide
    return det


def test_name_needs_majority_and_shows_score(det_bob, monkeypatch):
    _fake_deepface(monkeypatch, [("bob", 0.2), ("bob", 0.2), ("eve", 0.1)])
    _vote(det_bob, 2)
    assert det_bob.known_names == {}  # 2 votes : pas encore confirmé
    _vote(det_bob)
    assert det_bob.known_names == {1: "Bob"} and det_bob.scores[1] == 80  # (1 - 0.2) * 100


def test_wrong_first_guess_is_corrected_and_identity_rechecked(det_bob, monkeypatch):
    _fake_deepface(monkeypatch, [("eve", 0.2), ("bob", 0.2), ("bob", 0.2), None, None, None])
    _vote(det_bob, 3)
    assert det_bob.known_names[1] == "Bob"  # la 1re erreur n'est pas collante
    _vote(det_bob, 3)  # re-vérification : la personne n'est plus reconnue
    assert det_bob.known_names[1] == "Inconnu"


def test_spoof_attempt_is_flagged(det_bob, monkeypatch):
    from core.detector import SPOOF_EVENT
    _fake_deepface(monkeypatch, [ValueError("Spoof detected in the given image.")] * 3)
    _vote(det_bob, 3)
    assert det_bob.known_names[1] == SPOOF_EVENT


def test_face_threshold_and_model_settings(det):
    det.update_settings(face_threshold=0.2)
    assert det.effective_threshold() == 0.2 and Detector(os.path.dirname(det.faces_folder)).face_threshold == 0.2
    det.update_settings(face_model="Facenet512")  # même modèle : le seuil reste
    assert det.face_threshold == 0.2
    det.update_settings(face_model="ArcFace")
    assert det.face_model == "ArcFace" and det.face_threshold is None  # le seuil dépend du modèle
    det.update_settings(face_model="evil")
    assert det.face_model == "ArcFace"


def test_enrollment_quality_checks(det, monkeypatch):
    from tests.conftest import REAL_LIBS
    if not REAL_LIBS:
        pytest.skip("cv2 réel requis")
    _fake_deepface(monkeypatch, [])
    assert "trop petit" in Detector._face_quality(np.zeros((30, 30, 3), np.uint8))
    assert "floue" in Detector._face_quality(np.full((100, 100, 3), 128, np.uint8))  # image unie = sans détail
    assert Detector._face_quality(np.random.randint(0, 255, (100, 100, 3), np.uint8)) is None


def test_unknown_faces_are_kept_only_when_opted_in(det_bob, monkeypatch):
    _fake_deepface(monkeypatch, [None] * 6)
    _vote(det_bob, 3)
    assert det_bob.list_unknowns() == []  # option désactivée par défaut
    det_bob.reset_memory()
    det_bob.update_settings(keep_unknowns=True)
    _vote(det_bob, 3)
    assert len(det_bob.list_unknowns()) == 1


def test_unknown_folder_is_capped(det, monkeypatch):
    from core import detector
    clock = iter(range(1_700_000_000_000, 1_700_000_000_100))
    monkeypatch.setattr(detector.time, "time", lambda: next(clock) / 1000)
    for _ in range(detector.UNKNOWN_MAX + 5):
        det._save_unknown(np.zeros((10, 10, 3), np.uint8))
    assert len(det.list_unknowns()) == detector.UNKNOWN_MAX


def test_watchlist_alerts_only_watched_known_people(det, monkeypatch):
    sent = []
    monkeypatch.setattr(Detector, "send_alert", staticmethod(lambda name, when, details="": sent.append(name)))
    open(os.path.join(det.faces_folder, "Bob.jpg"), "wb").write(b"x")
    frame = np.zeros((20, 20, 3), np.uint8)
    det.check_and_log(frame, Box(), "Bob")
    assert sent == []
    det.set_watch("Bob", True)
    det.last_logged.clear()
    det.check_and_log(frame, Box(), "Bob")
    det.check_and_log(frame, Box(), "Eve")
    assert sent == ["Bob"]
    with pytest.raises(FileNotFoundError):
        det.set_watch("Zoe", True)  # inconnue de la galerie
    assert det.rename_person("Bob", "Rob") == "Rob" and det.watchlist == {"rob"}  # la surveillance suit le nom
    assert Detector(os.path.dirname(det.faces_folder)).watchlist == {"rob"}  # et survit au redémarrage
    det.erase_person("Rob")
    assert det.watchlist == set()
