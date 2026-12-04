import csv
import os
import time

import numpy as np
import pytest

from core import faces
from core.detector import CSV_MAX_BYTES, Detector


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


def test_csv_rotation(det):
    with open(det.csv_file, "a") as f:
        f.write("x" * (CSV_MAX_BYTES + 1))
    det.purge_old_logs()
    assert os.path.getsize(det.csv_file) < 200
    assert any(n.startswith("historique_") for n in os.listdir(det.logs_folder))


def test_cooldown_logs_once(det):
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    for name in ("Bob", "Bob", "Alice"):
        det.check_and_log(frame, Box(), name, "")
    with open(det.csv_file) as f:
        assert len(list(csv.reader(f))) == 1 + 2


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
