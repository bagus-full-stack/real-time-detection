"""Tests de la logique pure ; les dépendances lourdes (Qt, cv2, YOLO, DeepFace) sont simulées."""
import os, sys, time, types, tempfile, csv
import numpy as np


class _Any(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {"__init__": lambda self, *a, **k: None})


for m in ("cv2", "ultralytics", "PyQt6", "PyQt6.QtWidgets", "PyQt6.QtGui", "PyQt6.QtCore", "deepface"):
    sys.modules[m] = _Any(m)
sys.modules["cv2"].imwrite = lambda path, img: open(path, "wb").close() or True
sys.modules["cv2"].CAP_DSHOW = sys.modules["cv2"].CAP_ANY = 0
sys.modules["PyQt6.QtCore"].pyqtSignal = lambda *a: None
sys.modules["deepface"].DeepFace = object

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main


class Sig:
    def emit(self, *_): pass


def make_thread(tmp):
    t = main.YoloThread.__new__(main.YoloThread)
    t.logs_folder = tmp
    t.logs_img_folder = os.path.join(tmp, "captures")
    os.makedirs(t.logs_img_folder)
    t.csv_file = os.path.join(tmp, "historique.csv")
    with open(t.csv_file, "w", newline="") as f:
        csv.writer(f).writerow(["Date", "Heure", "Nom", "Details", "Image_Preuve"])
    t.lock = main.threading.RLock()
    t.known_names, t.known_details, t.last_logged = {}, {}, {}
    t.pending_ids, t.generation, t.log_cooldown = set(), 0, 30
    t.log_signal = Sig()
    return t


class Box:
    xyxy = [[0, 0, 10, 10]]


def touch(path, age_days):
    open(path, "w").close()
    old = time.time() - age_days * 86400
    os.utime(path, (old, old))


def test_clean_name():
    assert main.clean_name("Bob/../x") == "Bobx"
    assert main.clean_name("  Anne-Marie_2 ") == "Anne-Marie_2"
    assert main.clean_name("../..") == ""


def test_purge_only_old_own_files():
    with tempfile.TemporaryDirectory() as tmp:
        t = make_thread(tmp)
        old = os.path.join(t.logs_img_folder, "20200101_120000_Bob.jpg")
        new = os.path.join(t.logs_img_folder, "29990101_120000_Bob.jpg")
        foreign = os.path.join(tmp, "autre.jpg")  # pas à nous : jamais supprimé
        touch(old, 400); touch(new, 1); touch(foreign, 400)
        t.purge_old_logs()
        assert not os.path.exists(old) and os.path.exists(new) and os.path.exists(foreign)


def test_csv_rotation():
    with tempfile.TemporaryDirectory() as tmp:
        t = make_thread(tmp)
        with open(t.csv_file, "a") as f:
            f.write("x" * (main.CSV_MAX_BYTES + 1))
        t.purge_old_logs()
        assert os.path.getsize(t.csv_file) < 200
        assert any(n.startswith("historique_") for n in os.listdir(tmp))


def test_cooldown_logs_once():
    with tempfile.TemporaryDirectory() as tmp:
        t = make_thread(tmp)
        frame = np.zeros((20, 20, 3), dtype=np.uint8)
        t.check_and_log(frame, Box(), "Bob", "")
        t.check_and_log(frame, Box(), "Bob", "")
        t.check_and_log(frame, Box(), "Alice", "")
        with open(t.csv_file) as f:
            assert len(list(csv.reader(f))) == 1 + 2  # en-tête + Bob + Alice


def test_stale_result_discarded_after_reset():
    with tempfile.TemporaryDirectory() as tmp:
        t = make_thread(tmp)
        t.faces_folder = tmp
        t.enable_analysis = False
        t.pending_ids.add(1)
        t.reset_memory()  # la base change pendant l'analyse
        t.process_new_face(np.zeros((5, 5, 3), dtype=np.uint8), 1, 0)
        assert t.known_names == {} and 1 not in t.pending_ids


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
