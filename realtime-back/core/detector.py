"""Détection temps réel (YOLO + DeepFace) sans aucune dépendance à Qt ni FastAPI."""
import csv
import datetime
import glob
import logging
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

import cv2
import numpy as np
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
MODELS = ("yolo11n.pt", "yolo11n-pose.pt")
CSV_HEADER = ["Date", "Heure", "Nom", "Details", "Image_Preuve"]
EMOTION_FR = {
    "angry": "Colère", "disgust": "Dégoût", "fear": "Peur", "happy": "Joyeux",
    "sad": "Triste", "surprise": "Surpris", "neutral": "Neutre",
}


class Detector:
    def __init__(self, data_dir: str):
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
        self.current_model_name = MODELS[0]
        self.log_cooldown = 30

        self.model = None
        self.model_needs_reload = False
        self.pending_capture_name = None

        # État partagé (protégé par self.lock)
        self.lock = threading.RLock()
        self.known_names, self.known_details, self.last_logged = {}, {}, {}
        self.pending_ids = set()
        self.generation = 0  # incrémenté par reset_memory : invalide les résultats en vol
        self.stats = {}
        self.message = ""

        self._active = False
        self.executor = None
        self._proc_lock = threading.Lock()  # une image à la fois (tracking = état partagé)

        self.purge_old_logs()

    # ── Cycle de vie ──────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._active

    def start(self):
        if self._active:
            return
        try:
            self.model = self.load_model(self.current_model_name)
        except Exception as e:
            return self._fail(f"Modèle introuvable : {e}")
        self.executor = ThreadPoolExecutor(max_workers=1)
        with self.lock:
            self.message = "Système actif"
        self._active = True

    def stop(self):
        self._active = False
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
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
                    "model": self.current_model_name,
                    "deepface": DEEPFACE_AVAILABLE,
                },
            }

    # ── Réglages ──────────────────────────────────────────────────────

    def update_settings(self, tracking=None, face_rec=None, model=None):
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

    # ── Traitement des images ─────────────────────────────────────────────────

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

    def process_frame(self, data: bytes) -> bytes:
        """JPEG du navigateur -> JPEG annoté. ValueError si l'image est illisible."""
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("Image illisible")
        with self._proc_lock:
            if self.model_needs_reload:
                self.model = self.load_model(self.current_model_name)
                self.reset_memory()
                self.model_needs_reload = False
            annotated = self._process(frame)
        ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            raise ValueError("Encodage impossible")
        return buf.tobytes()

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
        return annotated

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
