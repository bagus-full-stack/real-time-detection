"""Détection temps réel (YOLO + DeepFace) sans aucune dépendance à Qt ni FastAPI."""
import csv
import datetime
import glob
import logging
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

import cv2
from ultralytics import YOLO

from core.faces import clean_name

try:
    from deepface import DeepFace
    DEEPFACE_AVAILABLE = True
except ImportError:
    DEEPFACE_AVAILABLE = False

log = logging.getLogger("detector")

RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "30"))  # RGPD
CSV_MAX_BYTES = 1_000_000
FACE_DISTANCE_THRESHOLD = float(os.getenv("FACE_DISTANCE_THRESHOLD", "0.30"))
MAX_FPS = 30
MODELS = ("yolo11n.pt", "yolo11n-pose.pt")
CSV_HEADER = ["Date", "Heure", "Nom", "Details", "Image_Preuve"]
EMOTION_FR = {
    "angry": "Colère", "disgust": "Dégoût", "fear": "Peur", "happy": "Joyeux",
    "sad": "Triste", "surprise": "Surpris", "neutral": "Neutre",
}


def open_camera(source: str):
    """Index (webcam) ou URL (RTSP/HTTP). DirectShow seulement sous Windows."""
    if source.isdigit():
        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        return cv2.VideoCapture(int(source), backend)
    return cv2.VideoCapture(source)


class Detector:
    def __init__(self, data_dir: str, camera_source: str = "0"):
        self.camera_source = camera_source
        self.model_folder = os.path.join(data_dir, "models")
        self.faces_folder = os.path.join(data_dir, "faces")
        self.logs_folder = os.path.join(data_dir, "logs")
        self.logs_img_folder = os.path.join(self.logs_folder, "captures")
        for folder in (self.model_folder, self.faces_folder, self.logs_img_folder):
            os.makedirs(folder, exist_ok=True)
        self.csv_file = os.path.join(self.logs_folder, "historique.csv")
        if not os.path.exists(self.csv_file):
            with open(self.csv_file, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(CSV_HEADER)

        # Réglages (modifiables à chaud)
        self.conf_threshold = 0.5
        self.enable_tracking = True
        self.enable_face_rec = False
        self.enable_analysis = False  # minimisation des données : âge/émotion sur demande
        self.use_hd = False
        self.current_model_name = MODELS[0]
        self.log_cooldown = 30

        self.model = None
        self.model_needs_reload = False
        self.resolution_needs_update = False
        self.pending_capture_name = None

        # État partagé (protégé par self.lock)
        self.lock = threading.RLock()
        self.known_names, self.known_details, self.last_logged = {}, {}, {}
        self.pending_ids = set()
        self.generation = 0  # incrémenté par reset_memory : invalide les résultats en vol
        self.stats = {}
        self.message = ""

        self._thread = None
        self._run_flag = False
        self.executor = None
        self._frame_cond = threading.Condition()
        self._jpeg = None
        self._frame_id = 0

        self.purge_old_logs()

    # ── Cycle de vie ──────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._run_flag = True
        self.executor = ThreadPoolExecutor(max_workers=1)
        self._thread = threading.Thread(target=self._run, name="detector", daemon=True)
        self._thread.start()

    def stop(self):
        self._run_flag = False
        if self._thread is not None:
            self._thread.join(5)
            if self._thread.is_alive():
                log.error("Thread caméra non arrêté après 5 s")
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
        with self._frame_cond:
            self._frame_cond.notify_all()
        self.reset_memory()

    def status(self) -> dict:
        with self.lock:
            return {
                "running": self.running,
                "message": self.message,
                "stats": dict(self.stats),
                "people": dict(self.known_names),
                "settings": {
                    "tracking": self.enable_tracking, "face_rec": self.enable_face_rec,
                    "hd": self.use_hd, "model": self.current_model_name,
                    "deepface": DEEPFACE_AVAILABLE,
                },
            }

    def frames(self):
        """Générateur bloquant de JPEG (pour MJPEG)."""
        last = 0
        while True:
            with self._frame_cond:
                self._frame_cond.wait_for(lambda: self._frame_id != last or not self._run_flag, timeout=2)
                if not self._run_flag:
                    return
                if self._frame_id == last:
                    continue
                last, jpeg = self._frame_id, self._jpeg
            yield jpeg

    # ── Réglages ──────────────────────────────────────────────────────

    def update_settings(self, tracking=None, face_rec=None, hd=None, model=None):
        if tracking is not None:
            self.enable_tracking = tracking
            if not tracking:
                self.enable_face_rec = False
                self.reset_memory()
        if face_rec is not None:
            self.enable_face_rec = face_rec and DEEPFACE_AVAILABLE
            if self.enable_face_rec:
                self.enable_tracking = True
                self.reset_memory()
        if hd is not None and hd != self.use_hd:
            self.use_hd, self.resolution_needs_update = hd, True
        if model is not None and model in MODELS and model != self.current_model_name:
            self.current_model_name, self.model_needs_reload = model, True

    def request_capture(self, name: str):
        self.pending_capture_name = name

    def reload_faces(self):
        """À appeler après modification de la galerie."""
        self.force_deepface_reload()
        self.reset_memory()

    def reset_memory(self):
        with self.lock:
            self.generation += 1
            self.pending_ids.clear()
            self.known_names.clear()
            self.known_details.clear()
            self.last_logged.clear()

    # ── Rétention ─────────────────────────────────────────────────────

    def purge_old_logs(self):
        """Supprime captures/CSV archivés trop vieux, archive le CSV trop gros."""
        limit = time.time() - RETENTION_DAYS * 86400
        # Uniquement nos propres fichiers : captures horodatées + CSV archivés
        targets = (glob.glob(os.path.join(self.logs_img_folder, "[0-9]" * 8 + "_" + "[0-9]" * 6 + "_*.jpg"))
                   + glob.glob(os.path.join(self.logs_folder, "historique_*.csv")))
        for path in targets:
            try:
                if os.path.getmtime(path) < limit:
                    os.remove(path)
            except OSError as e:
                log.warning("Purge impossible %s: %s", path, e)
        try:
            if os.path.getsize(self.csv_file) > CSV_MAX_BYTES:
                stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                shutil.move(self.csv_file, os.path.join(self.logs_folder, f"historique_{stamp}.csv"))
                with open(self.csv_file, "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow(CSV_HEADER)
        except OSError as e:
            log.warning("Rotation CSV impossible: %s", e)

    # ── Boucle caméra ─────────────────────────────────────────────────

    def load_model(self, filename):
        path = os.path.join(self.model_folder, filename)
        target = path if os.path.exists(path) else filename
        try:
            return YOLO(target)
        except Exception as e:
            log.error("Erreur chargement modèle : %s", e)
            return YOLO(filename)

    def _fail(self, msg):
        log.error(msg)
        with self.lock:
            self.message = "❌ " + msg

    def _run(self):
        try:
            self.model = self.load_model(self.current_model_name)
        except Exception as e:
            return self._fail(f"Modèle introuvable : {e}")
        cap = open_camera(self.camera_source)
        if not cap.isOpened():
            return self._fail("Caméra introuvable ou occupée")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        with self.lock:
            self.message = "Système actif"
        interval, failures = 1.0 / MAX_FPS, 0
        try:
            while self._run_flag:
                t0 = time.time()
                if self.resolution_needs_update:
                    w, h = (1280, 720) if self.use_hd else (640, 480)
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
                    self.resolution_needs_update = False
                if self.model_needs_reload:
                    self.model = self.load_model(self.current_model_name)
                    self.reset_memory()
                    self.model_needs_reload = False

                ret, frame = cap.read()
                if not ret:
                    failures += 1
                    if failures >= 30:
                        self._fail("Flux caméra perdu")
                        break
                    time.sleep(0.05)
                    continue
                failures = 0
                self._process(frame)
                time.sleep(max(0.0, interval - (time.time() - t0)))
        except Exception as e:  # ne jamais mourir en silence
            log.exception("Boucle caméra interrompue")
            self._fail(f"Erreur interne : {e}")
        finally:
            cap.release()
            self._run_flag = False
            with self._frame_cond:
                self._frame_cond.notify_all()

    def _process(self, frame):
        if self.enable_tracking:
            results = self.model.track(frame, persist=True, conf=self.conf_threshold, verbose=False)
        else:
            results = self.model(frame, conf=self.conf_threshold, verbose=False)
        result = results[0]
        annotated = result.plot()

        if self.pending_capture_name and result.boxes:
            try:
                best = max(result.boxes, key=lambda b: (b.xyxy[0][2] - b.xyxy[0][0]) * (b.xyxy[0][3] - b.xyxy[0][1]))
                if self.model.names[int(best.cls[0])] == "person":
                    name = self.pending_capture_name
                    if self.save_new_face(frame, best, name):
                        self.pending_capture_name = None
                        self.reset_memory()
                        with self.lock:
                            self.message = f"{name} enregistré dans la base."
            except Exception as e:
                log.warning("Capture manuelle échouée: %s", e)

        stats = {}
        do_faces = self.enable_tracking and DEEPFACE_AVAILABLE and "pose" not in self.current_model_name
        if result.boxes:
            for box in result.boxes:
                cls_name = self.model.names[int(box.cls[0])]
                stats[cls_name] = stats.get(cls_name, 0) + 1
                if not (do_faces and cls_name == "person" and box.id is not None):
                    continue
                track_id = int(box.id[0])
                with self.lock:
                    known = track_id in self.known_names
                    pending = track_id in self.pending_ids
                if self.enable_face_rec and not known and not pending:
                    crop = self.get_crop(frame, box, head_only=True).copy()
                    with self.lock:
                        self.pending_ids.add(track_id)
                        gen = self.generation
                    try:
                        self.executor.submit(self.process_new_face, crop, track_id, gen)
                    except RuntimeError:  # executor arrêté
                        with self.lock:
                            self.pending_ids.discard(track_id)
                with self.lock:
                    name = self.known_names.get(track_id)
                    details = self.known_details.get(track_id, "")
                if name is not None:
                    self.check_and_log(frame, box, name, details)
                    self.draw_custom_label(annotated, box, f"{name} {details}", name)
        if "pose" in self.current_model_name and result.keypoints is not None:
            stats["Squelettes"] = len(result.keypoints)

        with self.lock:
            self.stats = stats
        ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            with self._frame_cond:
                self._jpeg, self._frame_id = buf.tobytes(), self._frame_id + 1
                self._frame_cond.notify_all()

    # ── Reconnaissance, logs, galerie ─────────────────────────────────

    def process_new_face(self, crop, track_id, gen):
        """Exécuté dans le worker DeepFace (pas dans le thread caméra)."""
        try:
            if crop.size == 0:
                return
            found_name = "Inconnu"
            if os.listdir(self.faces_folder):
                try:
                    dfs = DeepFace.find(img_path=crop, db_path=self.faces_folder,
                                        model_name="Facenet512", distance_metric="cosine",
                                        threshold=FACE_DISTANCE_THRESHOLD,
                                        enforce_detection=True, silent=True)
                    if len(dfs) > 0 and not dfs[0].empty:
                        path = dfs[0].iloc[0]["identity"]
                        found_name = os.path.splitext(os.path.basename(path))[0].capitalize()
                except ValueError:
                    pass  # aucun visage détectable : reste Inconnu
                except Exception as e:
                    log.warning("DeepFace.find: %s", e)
            details = ""
            if self.enable_analysis:
                try:
                    objs = DeepFace.analyze(img_path=crop, actions=["age", "gender", "emotion"],
                                            enforce_detection=False, silent=True)
                    if objs:
                        res = objs[0]
                        emo = EMOTION_FR.get(res["dominant_emotion"], res["dominant_emotion"])
                        details = f"({res['age']}a, {emo})"
                except Exception as e:
                    log.warning("DeepFace.analyze: %s", e)
            with self.lock:
                if gen == self.generation:  # sinon la base a changé pendant l'analyse
                    self.known_names[track_id] = found_name
                    self.known_details[track_id] = details
        finally:
            with self.lock:
                self.pending_ids.discard(track_id)

    def check_and_log(self, full_frame, box, name, details):
        """CSV + photo preuve, avec cooldown par personne."""
        now = datetime.datetime.now()
        with self.lock:
            if now.timestamp() - self.last_logged.get(name, 0) < self.log_cooldown:
                return
            self.last_logged[name] = now.timestamp()
        filename = f"{now.strftime('%Y%m%d_%H%M%S')}_{clean_name(name) or 'x'}.jpg"
        crop = self.get_crop(full_frame, box)
        if crop.size > 0:
            cv2.imwrite(os.path.join(self.logs_img_folder, filename), crop)
        try:
            with open(self.csv_file, "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow([now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), name, details, filename])
            with self.lock:
                self.message = f"📝 Log: {name} détecté et enregistré."
        except OSError as e:
            log.error("Erreur log CSV: %s", e)

    def save_new_face(self, full_frame, box, name):
        crop = self.get_crop(full_frame, box)
        safe = clean_name(name)
        if crop.size == 0 or not safe:
            return False
        try:
            if not cv2.imwrite(os.path.join(self.faces_folder, f"{safe}.jpg"), crop):
                return False
            self.force_deepface_reload()
            return True
        except Exception as e:
            log.error("save_new_face: %s", e)
            return False

    def force_deepface_reload(self):
        for pkl in glob.glob(os.path.join(self.faces_folder, "*.pkl")):
            try:
                os.remove(pkl)
            except OSError as e:
                log.warning("Suppression %s: %s", pkl, e)

    @staticmethod
    def get_crop(frame, box, head_only=False):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        if head_only:  # le visage est dans le tiers haut de la silhouette
            y2 = y1 + (y2 - y1) // 3
        h, w, _ = frame.shape
        pad_x, pad_y = int((x2 - x1) * 0.05), int((y2 - y1) * 0.05)
        return frame[max(0, y1 - pad_y):min(h, y2 + pad_y), max(0, x1 - pad_x):min(w, x2 + pad_x)]

    @staticmethod
    def draw_custom_label(img, box, text, name):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        color = (0, 255, 0) if name != "Inconnu" else (0, 0, 255)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        (w, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        cv2.rectangle(img, (x1, y1 - 25), (x1 + w, y1), color, -1)
        cv2.putText(img, text, (x1, y1 - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
