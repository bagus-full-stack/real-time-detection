"""Détection temps réel (YOLO + DeepFace) sans aucune dépendance à Qt ni FastAPI."""
import csv
import datetime
import glob
import io
import json
import logging
import math
import os
import shutil
import sqlite3
import re
import threading
import time
import urllib.request
import zipfile
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

import cv2
import numpy as np
from ultralytics import YOLO

from core import areas, faces
from core.db import FIELDS, get_db
from core.faces import clean_name, next_photo_path, person_of
from core.stats import LINE_IN, LINE_OUT, NOT_PEOPLE, SPOOF_EVENT, ZONE_EVENT

try:
    from deepface import DeepFace
    DEEPFACE_AVAILABLE = True
except ImportError:
    DEEPFACE_AVAILABLE = False

log = logging.getLogger("detector")

DEFAULT_RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "30"))  # RGPD ; réglable ensuite depuis l'interface
ALERT_WEBHOOK_URL = os.getenv("ALERT_WEBHOOK_URL", "")  # Slack/Discord/n8n... (POST JSON)
ALERT_ON_KNOWN = os.getenv("ALERT_ON_KNOWN") == "1"  # sinon : seulement "Inconnu" et les entrées de zone
FACE_MODELS = ("Facenet512", "ArcFace", "Facenet")
VOTE_WINDOW, VOTES_NEEDED = 5, 3  # un nom n'est affiché qu'après 3 reconnaissances dont la majorité concorde
VOTE_INTERVAL = 1.0  # s entre deux analyses d'une personne pas encore confirmée
RECHECK_SECONDS = 10.0  # s entre deux re-vérifications d'une personne confirmée
MIN_FACE_PX = 60  # enregistrement : visage plus petit refusé
MIN_SHARPNESS = float(os.getenv("MIN_SHARPNESS", "40"))  # variance du Laplacien ; en dessous : image floue (à calibrer)
UNKNOWN_MAX, UNKNOWN_TTL_DAYS = 30, 3  # inconnus gardés (opt-in) : nombre et durée maximums
UNKNOWN_RE = re.compile(r"\d{10,}\.jpg")
STREAM_FPS = 5  # caméras IP : images analysées par seconde
FACE_DISTANCE_THRESHOLD = float(os.getenv("FACE_DISTANCE_THRESHOLD", "0.30"))
CAPTURE_TIMEOUT = 30  # s : au-delà, "Ajouter l'inconnu" est annulé
MODELS = ("yolo26n.pt", "yolo26n-pose.pt")
LOST_AFTER_FAILS = 30  # lectures ratées de suite avant de déclarer le flux perdu
LINE_GUARD = 2.0  # s : une même personne ne compte qu'une traversée par ligne dans ce délai (le cadre qui tremble sur la ligne)
RECONNECT_DELAY = 5.0  # s entre deux tentatives de reconnexion d'une caméra IP
TRACK_TTL = 600.0  # s : un identifiant de suivi non revu depuis ce délai est oublié


class Detector:
    def __init__(self, data_dir: str, name: str = ""):
        self.model_folder = os.path.join(data_dir, "models")
        self.faces_folder = os.path.join(data_dir, "faces")
        self.logs_folder = os.path.join(data_dir, "logs")
        self.logs_img_folder = os.path.join(self.logs_folder, "captures")
        for folder in (self.model_folder, self.faces_folder, self.logs_img_folder):
            os.makedirs(folder, exist_ok=True)
        self.db = get_db(data_dir)  # historique + réglages, partagés par tous les détecteurs

        # Réglages (modifiables à chaud)
        self.conf_threshold = 0.5
        self.enable_tracking = True
        self.enable_face_rec = False
        self.current_model_name = MODELS[0]
        self.log_cooldown = 30
        self.reload_shared()
        self.unknown_folder = os.path.join(data_dir, "unknown")
        # zones et lignes de cette caméra (fractions 0..1 de l'image), gardées dans la base : elles survivent à un redémarrage
        self.area_key = f"areas:{name}"
        saved = self.db.all_settings().get(self.area_key) or {}
        self.zones, self.lines = saved.get("zones", []), saved.get("lines", [])
        self.last_pos, self.line_seen = {}, {}  # personne suivie -> (centre, instant) ; (personne, ligne) -> instant
        self._reset_counts()

        self.model = None
        self.model_needs_reload = False
        self.pending_capture_name = None
        self.pending_capture_until = 0.0

        # État partagé (protégé par self.lock)
        self.lock = threading.RLock()
        self.known_names, self.last_logged = {}, {}
        self.votes, self.scores, self.last_check, self.unknown_saved = {}, {}, {}, set()  # vote par personne suivie
        self.pending_ids = set()
        self.generation = 0  # incrémenté par reset_memory : invalide les résultats en vol
        self.stats = {}
        self.message = ""

        self._active = False
        self.executor = None
        self._proc_lock = threading.Lock()  # une image à la fois (tracking = état partagé)
        self._thread = None
        self._start_lock = threading.Lock()  # deux /camera/start simultanés ne démarrent qu'une session
        self._stop_evt = threading.Event()  # un par session : une boucle caméra IP périmée ne touche pas la suivante
        self.latest_jpeg = None  # caméra IP : dernière image annotée
        self._last_purge = time.time()

        self.purge_old_logs()

    def reload_shared(self):
        """Réglages communs à tous les détecteurs, relus depuis settings.json."""
        saved = self.db.all_settings()
        self.retention_days = int(saved.get("retention_days", DEFAULT_RETENTION_DAYS))
        self.blur_captures = bool(saved.get("blur_captures", False))
        model = saved.get("face_model") if saved.get("face_model") in FACE_MODELS else FACE_MODELS[0]
        changed = (model, saved.get("face_threshold")) != (getattr(self, "face_model", model), getattr(self, "face_threshold", saved.get("face_threshold")))
        self.face_model = model
        self.face_threshold = saved.get("face_threshold")  # None = seuil par défaut du modèle
        self.anti_spoofing = bool(saved.get("anti_spoofing", False))
        self.keep_unknowns = bool(saved.get("keep_unknowns", False))  # opt-in : conserve des visages non consentis
        self.watchlist = {n.lower() for n in saved.get("watchlist", [])}  # arrivée de ces personnes = alerte
        if changed and hasattr(self, "lock"):
            self.reset_memory()  # les noms déjà confirmés l'étaient avec l'ancien modèle/seuil

    def _save_settings(self):
        self.db.save_settings({"retention_days": self.retention_days, "blur_captures": self.blur_captures,
                               "face_model": self.face_model, "face_threshold": self.face_threshold,
                               "anti_spoofing": self.anti_spoofing, "keep_unknowns": self.keep_unknowns,
                               "watchlist": sorted(self.watchlist)})

    # ── Cycle de vie ──────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._active

    def start(self, url=None):
        """url = flux d'une caméra IP (RTSP/HTTP) lu côté serveur ; sinon les images viennent du navigateur."""
        with self._start_lock:
            if self._active:
                return
            try:
                self.model = self.load_model(self.current_model_name)
            except Exception as e:
                return self._fail(f"Modèle introuvable : {e}")
            self.model_needs_reload = False  # le modèle courant vient d'être chargé
            self.executor = ThreadPoolExecutor(max_workers=1)
            self._stop_evt = threading.Event()
            with self.lock:
                self.message = "Système actif"
            self._active = True
            if url:
                self._thread = threading.Thread(target=self._stream_loop, args=(url, self._stop_evt), name="ipcam", daemon=True)
                self._thread.start()

    def stop(self):
        self._active = False
        self._stop_evt.set()
        self.pending_capture_name = None
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
        with self._proc_lock:
            self.model = None  # libère la mémoire quand personne n'utilise le détecteur
            self._reset_counts()
            self.latest_jpeg = None
        self.reset_memory()

    def _stream_loop(self, url, stop):
        """Lit le flux tant que la session vit ; si le flux tombe, retente toutes les RECONNECT_DELAY s."""
        connected = False
        try:
            while not stop.is_set():
                cap = cv2.VideoCapture(url)
                cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)  # sans cela, read() peut bloquer à jamais sur un flux mort
                try:
                    if not cap.isOpened():
                        if not connected:  # premier essai : l'utilisateur doit savoir tout de suite
                            return self._fail("Caméra IP injoignable")
                    else:
                        connected = True
                        if not self._read_frames(cap, stop):
                            return  # arrêt en cours
                        self._fail("Flux caméra perdu, reconnexion…")
                finally:
                    cap.release()
                stop.wait(RECONNECT_DELAY)
        except Exception as e:  # ne jamais mourir en silence
            log.exception("Boucle caméra IP interrompue")
            self._fail(f"Erreur interne : {e}")
        finally:
            if self._stop_evt is stop:  # pas une session plus récente
                self.stop()

    def _read_frames(self, cap, stop) -> bool:
        """True si le flux a été perdu (LOST_AFTER_FAILS lectures ratées de suite), False si la session s'arrête."""
        failures = 0
        while not stop.is_set():
            t0 = time.time()
            ok, frame = cap.read()
            if not ok:
                failures += 1
                if failures >= LOST_AFTER_FAILS:
                    return True
                time.sleep(0.1)
                continue
            failures = 0
            try:
                self.latest_jpeg = self.process_image(frame)
            except ValueError:  # arrêt en cours : plus de modèle
                return False
            with self.lock:
                if self.message.startswith("❌"):  # flux revenu
                    self.message = "Système actif"
            time.sleep(max(0.0, 1.0 / STREAM_FPS - (time.time() - t0)))
        return False

    def status(self) -> dict:
        with self.lock:
            return {
                "running": self.running,
                "message": self.message,
                "stats": dict(self.stats),
                "people": dict(self.known_names),
                "settings": {
                    "tracking": self.enable_tracking, "face_rec": self.enable_face_rec,
                    "model": self.current_model_name, "blur_captures": self.blur_captures,
                    "zones": [dict(z) for z in self.zones], "lines": [dict(ln) for ln in self.lines],
                    "face_model": self.face_model, "face_models": list(FACE_MODELS),
                    "face_threshold": round(self.effective_threshold(), 2),
                    "anti_spoofing": self.anti_spoofing, "keep_unknowns": self.keep_unknowns,
                    "deepface": DEEPFACE_AVAILABLE,
                },
            }

    # ── Réglages ──────────────────────────────────────────────────────

    def update_settings(self, tracking=None, face_rec=None, model=None, blur_captures=None, face_model=None,
                        face_threshold=None, anti_spoofing=None, keep_unknowns=None):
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
        changed = False
        if blur_captures is not None and blur_captures != self.blur_captures:
            self.blur_captures, changed = blur_captures, True
        if face_model in FACE_MODELS and face_model != self.face_model:
            self.face_model, self.face_threshold, changed = face_model, None, True  # le seuil dépend du modèle
            self.reload_faces()
        if face_threshold is not None and face_threshold != self.face_threshold:
            self.face_threshold, changed = face_threshold, True
            self.reset_memory()
        if anti_spoofing is not None and anti_spoofing != self.anti_spoofing:
            self.anti_spoofing, changed = anti_spoofing, True
        if keep_unknowns is not None and keep_unknowns != self.keep_unknowns:
            self.keep_unknowns, changed = keep_unknowns, True
        if changed:
            self._save_settings()

    def effective_threshold(self) -> float:
        if self.face_threshold is not None:
            return self.face_threshold
        if self.face_model == FACE_MODELS[0]:
            return FACE_DISTANCE_THRESHOLD
        from deepface.modules import verification  # seuils recommandés par DeepFace pour les autres modèles
        return verification.find_threshold(self.face_model, "cosine")

    def set_areas(self, zones: list[dict], lines: list[dict]):
        """Remplace toutes les zones et lignes. ValueError si invalide ; les compteurs repartent de zéro."""
        zones, lines = areas.clean_areas(zones, lines)
        with self._proc_lock:
            self.zones, self.lines = zones, lines
            self._reset_counts()
        self.db.save_settings({self.area_key: {"zones": zones, "lines": lines}})

    def _reset_counts(self):
        self.zone_inside = {z["name"]: set() for z in self.zones}
        self.zone_entries = {z["name"]: 0 for z in self.zones}
        self.line_counts = {ln["name"]: [0, 0] for ln in self.lines}  # [entrées, sorties]
        self.last_pos.clear()
        self.line_seen.clear()

    def set_retention(self, days: int):
        self.retention_days = days
        self._save_settings()
        self.purge_old_logs()

    def request_capture(self, name: str):
        self.pending_capture_name, self.pending_capture_until = name, time.time() + CAPTURE_TIMEOUT

    def reload_faces(self):
        """À appeler après modification de la galerie."""
        self.force_deepface_reload()
        self.reset_memory()

    def reset_memory(self):
        with self.lock:
            self.generation += 1
            self.pending_ids.clear()
            self.known_names.clear()
            self.last_logged.clear()
            self.votes.clear()
            self.scores.clear()
            self.last_check.clear()
            self.unknown_saved.clear()

    # ── Rétention ─────────────────────────────────────────────────────

    def purge_old_logs(self):
        """Supprime les lignes d'historique et les captures plus vieilles que la rétention."""
        limit = time.time() - self.retention_days * 86400
        self.db.purge_before(datetime.date.fromtimestamp(limit).isoformat())
        # Uniquement nos propres fichiers : captures horodatées
        targets = glob.glob(os.path.join(self.logs_img_folder, "[0-9]" * 8 + "_" + "[0-9]" * 6 + "_*.jpg"))
        unk_limit = time.time() - UNKNOWN_TTL_DAYS * 86400
        for path in glob.glob(os.path.join(self.unknown_folder, "*.jpg")):
            try:
                if os.path.getmtime(path) < unk_limit:
                    os.remove(path)
            except OSError as e:
                log.warning("Purge impossible %s: %s", path, e)
        for path in targets:
            try:
                if os.path.getmtime(path) < limit:
                    os.remove(path)
            except OSError as e:
                log.warning("Purge impossible %s: %s", path, e)

    def prune_tracks(self):
        """Les identifiants de suivi ne font qu'augmenter : sur une caméra 24h/24, on oublie les anciens."""
        cutoff = time.time() - TRACK_TTL
        with self.lock:
            for tid in [t for t, seen in self.last_check.items() if seen < cutoff]:
                for per_track in (self.last_check, self.votes, self.scores, self.known_names):
                    per_track.pop(tid, None)
                self.unknown_saved.discard(tid)
        # les positions sont lues sous _proc_lock (comme ici) ; elles n'ont rien à voir avec la reconnaissance faciale
        self.last_pos = {t: v for t, v in self.last_pos.items() if v[1] >= cutoff}
        self.line_seen = {k: t for k, t in self.line_seen.items() if t >= cutoff}

    # ── Traitement des images ─────────────────────────────────────────────────

    def load_model(self, filename):
        # ultralytics télécharge le fichier à ce chemin s'il manque : il reste dans le volume
        return YOLO(os.path.join(self.model_folder, filename))

    def _fail(self, msg):
        log.error(msg)
        with self.lock:
            self.message = "❌ " + msg

    def process_frame(self, data: bytes) -> bytes:
        """JPEG du navigateur -> JPEG annoté. ValueError si l'image est illisible."""
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("Image illisible")
        return self.process_image(frame)

    def process_image(self, frame) -> bytes:
        with self._proc_lock:
            if self.model is None:
                raise ValueError("Caméra arrêtée")
            if self.model_needs_reload:
                self.model = self.load_model(self.current_model_name)
                self.reset_memory()
                self.model_needs_reload = False
            if time.time() - self._last_purge > 3600:  # serveur long-vivant : purge RGPD régulière
                self._last_purge = time.time()
                self.purge_old_logs()
                self.prune_tracks()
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

        if self.pending_capture_name and time.time() > self.pending_capture_until:
            self.pending_capture_name = None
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
        inside_now = {z["name"]: set() for z in self.zones}
        self._draw_areas(annotated)
        do_faces = self.enable_tracking and DEEPFACE_AVAILABLE and "pose" not in self.current_model_name
        if result.boxes:
            for box in result.boxes:
                cls_name = self.model.names[int(box.cls[0])]
                stats[cls_name] = stats.get(cls_name, 0) + 1
                if cls_name == "person" and box.id is not None and (self.zones or self.lines):
                    self._track_areas(frame, box, inside_now)
                if not (do_faces and cls_name == "person" and box.id is not None):
                    continue
                track_id = int(box.id[0])
                now_t = time.time()
                with self.lock:
                    pending = track_id in self.pending_ids
                    wait = RECHECK_SECONDS if track_id in self.known_names else VOTE_INTERVAL
                    due = now_t - self.last_check.get(track_id, 0) >= wait
                if self.enable_face_rec and not pending and due:
                    crop = self.get_crop(frame, box, head_only=True).copy()
                    with self.lock:
                        self.pending_ids.add(track_id)
                        self.last_check[track_id] = now_t
                        gen = self.generation
                    try:
                        self.executor.submit(self.process_new_face, crop, track_id, gen)
                    except RuntimeError:  # executor arrêté
                        with self.lock:
                            self.pending_ids.discard(track_id)
                with self.lock:
                    name = self.known_names.get(track_id)
                    score = self.scores.get(track_id)
                if name is not None:
                    pct = f"{score}%" if score is not None else ""
                    self.check_and_log(frame, box, name, pct)  # le score va dans la colonne Details du log
                    self.draw_custom_label(annotated, box, f"{name} {pct}".strip(), name)
        self.zone_inside = inside_now
        for z in self.zones:
            stats[f"Zone {z['name']} · présents"] = len(inside_now[z["name"]])
            stats[f"Zone {z['name']} · entrées"] = self.zone_entries[z["name"]]
        for ln in self.lines:
            stats[f"Ligne {ln['name']} · entrées"], stats[f"Ligne {ln['name']} · sorties"] = self.line_counts[ln["name"]]
        if "pose" in self.current_model_name and result.keypoints is not None:
            stats["Squelettes"] = len(result.keypoints)

        with self.lock:
            self.stats = stats
        return annotated

    def _track_areas(self, frame, box, inside_now):
        """Entrées dans les zones et traversées des lignes pour une personne suivie."""
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        tid, now = int(box.id[0]), time.time()
        cur = ((x1 + x2) / 2 / w, (y1 + y2) / 2 / h)
        for z in self.zones:
            if areas.inside(z["rect"], cur):
                inside_now[z["name"]].add(tid)
                if tid not in self.zone_inside[z["name"]]:
                    # shortcut: un identifiant de suivi perdu puis recréé compte une entrée de plus ; OK en usage normal
                    self.zone_entries[z["name"]] += 1
                    self.check_and_log(frame, box, ZONE_EVENT, z["name"])
        prev = self.last_pos.get(tid)
        if prev:
            for ln in self.lines:
                way = areas.crossed(ln["a"], ln["b"], prev[0], cur)
                if way and now - self.line_seen.get((tid, ln["name"]), 0) > LINE_GUARD:
                    self.line_seen[(tid, ln["name"])] = now
                    self.line_counts[ln["name"]][0 if way > 0 else 1] += 1
                    self.check_and_log(frame, box, LINE_IN if way > 0 else LINE_OUT, ln["name"], cooldown=False)
        self.last_pos[tid] = (cur, now)

    def _draw_areas(self, img):
        h, w = img.shape[:2]
        font = cv2.FONT_HERSHEY_SIMPLEX
        for z in self.zones:
            x1, y1, x2, y2 = (int(z["rect"][0] * w), int(z["rect"][1] * h), int(z["rect"][2] * w), int(z["rect"][3] * h))
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 200, 255), 2)
            cv2.putText(img, z["name"], (x1 + 4, y1 + 18), font, 0.5, (0, 200, 255), 1)
        for ln in self.lines:
            a, b = (int(ln["a"][0] * w), int(ln["a"][1] * h)), (int(ln["b"][0] * w), int(ln["b"][1] * h))
            cv2.line(img, a, b, (255, 200, 0), 2)
            mid, (dx, dy) = ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2), (b[0] - a[0], b[1] - a[1])
            n = math.hypot(dx, dy) or 1
            # la flèche part du côté « entrée » : celui de la normale (-dy, dx), où areas.side() est positif
            cv2.arrowedLine(img, mid, (int(mid[0] - dy / n * 30), int(mid[1] + dx / n * 30)), (255, 200, 0), 2, tipLength=0.4)
            cv2.putText(img, ln["name"], (a[0] + 4, a[1] + 18), font, 0.5, (255, 200, 0), 1)

    # ── Reconnaissance, logs, galerie ─────────────────────────────────

    def process_new_face(self, crop, track_id, gen):
        """Exécuté dans le worker DeepFace. Un résultat = un vote ; le nom s'affiche quand la majorité concorde."""
        try:
            if crop.size == 0:
                return
            found_name, score = "Inconnu", None
            if os.listdir(self.faces_folder):
                try:
                    dfs = DeepFace.find(img_path=crop, db_path=self.faces_folder,
                                        model_name=self.face_model, distance_metric="cosine",
                                        threshold=self.effective_threshold(),
                                        enforce_detection=True, silent=True, anti_spoofing=self.anti_spoofing)
                    if len(dfs) > 0 and not dfs[0].empty:
                        row = dfs[0].iloc[0]
                        found_name = person_of(os.path.splitext(os.path.basename(row["identity"]))[0]).capitalize()
                        score = round((1 - float(row["distance"])) * 100)  # similarité cosinus en %
                except ValueError as e:
                    if "spoof" in str(e).lower():
                        found_name = SPOOF_EVENT
                    # sinon : aucun visage détectable, reste Inconnu
                except Exception as e:
                    log.warning("DeepFace.find: %s", e)
            save_unknown = False
            with self.lock:
                if gen != self.generation:  # sinon la base a changé pendant l'analyse
                    return
                votes = self.votes.setdefault(track_id, deque(maxlen=VOTE_WINDOW))
                votes.append((found_name, score))
                top, count = Counter(n for n, _ in votes).most_common(1)[0]
                if len(votes) >= VOTES_NEEDED and count * 2 > len(votes):
                    scores = [sc for n, sc in votes if n == top and sc is not None]
                    self.known_names[track_id] = top
                    self.scores[track_id] = round(sum(scores) / len(scores)) if scores else None
                    if top == "Inconnu" and self.keep_unknowns and track_id not in self.unknown_saved:
                        self.unknown_saved.add(track_id)
                        save_unknown = True
            if save_unknown:
                self._save_unknown(crop)
        finally:
            with self.lock:
                self.pending_ids.discard(track_id)

    # ── Inconnus récents (opt-in) : nommer un visage sans attendre qu'il repasse devant la caméra ──

    def _save_unknown(self, crop):
        os.makedirs(self.unknown_folder, exist_ok=True)
        cv2.imwrite(os.path.join(self.unknown_folder, f"{int(time.time() * 1000)}.jpg"), crop)
        files = sorted(self.list_unknowns())  # le plus ancien d'abord
        for old in files[:-UNKNOWN_MAX]:
            os.remove(os.path.join(self.unknown_folder, old))

    def list_unknowns(self) -> list[str]:
        if not os.path.isdir(self.unknown_folder):
            return []
        return sorted((f for f in os.listdir(self.unknown_folder) if UNKNOWN_RE.fullmatch(f)), reverse=True)

    def unknown_path(self, filename: str) -> str:
        if not UNKNOWN_RE.fullmatch(filename):
            raise ValueError("Nom de fichier invalide")
        path = os.path.join(self.unknown_folder, filename)
        if not os.path.isfile(path):
            raise FileNotFoundError(filename)
        return path

    def name_unknown(self, filename: str, name: str):
        """Ajoute le visage inconnu à la galerie sous ce nom (nouvelle photo si la personne existe déjà)."""
        path, safe = self.unknown_path(filename), clean_name(name)
        if not safe:
            raise ValueError("Nom invalide")
        shutil.move(path, next_photo_path(self.faces_folder, safe))
        self.reload_faces()

    def delete_unknown(self, filename: str):
        os.remove(self.unknown_path(filename))

    # ── Liste de surveillance : alerte à l'arrivée de ces personnes ──

    def set_watch(self, name: str, watch: bool):
        faces.face_files(self.faces_folder, name)  # valide le nom, 404 si inconnu
        (self.watchlist.add if watch else self.watchlist.discard)(name.lower())
        self._save_settings()

    def rename_person(self, old: str, new: str) -> str:
        safe = faces.rename_face(self.faces_folder, old, new)
        if old.lower() in self.watchlist:
            self.watchlist.discard(old.lower())
            self.watchlist.add(safe.lower())
            self._save_settings()
        self.reload_faces()
        return safe

    def check_and_log(self, full_frame, box, name, details="", cooldown=True):
        """Historique + photo preuve, avec cooldown par personne (par zone pour les entrées de zone ; aucun pour les passages)."""
        now = datetime.datetime.now()
        key = f"{name}|{details}" if name == ZONE_EVENT else name
        with self.lock:
            if cooldown and now.timestamp() - self.last_logged.get(key, 0) < self.log_cooldown:
                return
            self.last_logged[key] = now.timestamp()
        filename = f"{now.strftime('%Y%m%d_%H%M%S')}_{clean_name(name) or 'x'}.jpg"
        crop = self.get_crop(full_frame, box)
        if crop.size > 0:
            if self.blur_captures:  # la tête est dans le tiers haut ; .copy() : ne pas flouter l'image en cours
                crop = crop.copy()
                head = crop.shape[0] // 3
                crop[:head] = cv2.GaussianBlur(crop[:head], (51, 51), 0)
            cv2.imwrite(os.path.join(self.logs_img_folder, filename), crop)
        try:
            self.db.add_log(now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), name, details, filename)
            with self.lock:
                self.message = f"📝 Log: {name} détecté et enregistré."
        except (OSError, sqlite3.Error) as e:
            log.error("Erreur d'écriture de l'historique: %s", e)
        if (name in NOT_PEOPLE and name not in (LINE_IN, LINE_OUT)) or ALERT_ON_KNOWN or name.lower() in self.watchlist:
            self.send_alert(name, now, details if name == ZONE_EVENT else "")  # un passage n'alerte pas : il se compte

    @staticmethod
    def send_alert(name, when, details=""):
        if not ALERT_WEBHOOK_URL.startswith(("http://", "https://")):
            return
        text = f"{name}{f' ({details})' if details else ''} détecté à {when:%H:%M:%S}"
        body = json.dumps({"event": name, "time": when.isoformat(timespec="seconds"),
                           "text": text, "content": text}).encode()  # text = Slack, content = Discord

        def post():
            try:
                req = urllib.request.Request(ALERT_WEBHOOK_URL, body, {"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=5).close()
            except Exception as e:
                log.warning("Alerte non envoyée: %s", e)
        threading.Thread(target=post, daemon=True).start()

    def save_new_face(self, full_frame, box, name):
        crop = self.get_crop(full_frame, box, head_only=True)  # le visage, pas la silhouette
        safe = clean_name(name)
        if crop.size == 0 or not safe:
            return False
        problem = self._face_quality(crop)
        if problem:  # la capture reste en attente (30 s) : une meilleure image peut suivre
            with self.lock:
                self.message = "⚠ " + problem
            return False
        try:
            if not cv2.imwrite(next_photo_path(self.faces_folder, safe), crop):
                return False
            self.force_deepface_reload()
            return True
        except Exception as e:
            log.error("save_new_face: %s", e)
            return False

    # ── RGPD : export et effacement des données d'une personne ───────

    def export_person(self, name) -> bytes:
        files = faces.face_files(self.faces_folder, name)  # valide aussi le nom
        rows = self.db.person_logs(name)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for path in files:
                z.write(path, "photos/" + os.path.basename(path))
            for r in rows:
                img = os.path.join(self.logs_img_folder, os.path.basename(r[4]))
                if os.path.isfile(img):
                    z.write(img, "captures/" + os.path.basename(img))
            out = io.StringIO()
            csv.writer(out).writerows([FIELDS, *rows])
            z.writestr("historique.csv", out.getvalue())
        return buf.getvalue()

    def erase_person(self, name):
        """Droit à l'effacement : photos, lignes d'historique et captures de cette personne."""
        faces.face_files(self.faces_folder, name)  # valide le nom, 404 si inconnu
        with self._proc_lock:
            for r in self.db.person_logs(name):
                try:
                    os.remove(os.path.join(self.logs_img_folder, os.path.basename(r[4])))
                except OSError:
                    pass
            self.db.delete_person_logs(name)
            faces.delete_face(self.faces_folder, name)
        if name.lower() in self.watchlist:
            self.watchlist.discard(name.lower())
            self._save_settings()
        self.reload_faces()

    @staticmethod
    def _face_quality(crop):
        """Message d'erreur si la photo est inutilisable pour la reconnaissance, sinon None."""
        if min(crop.shape[:2]) < MIN_FACE_PX:
            return "Visage trop petit : rapprochez-vous."
        if cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() < MIN_SHARPNESS:
            return "Image floue : ne bougez pas."
        if DEEPFACE_AVAILABLE:
            try:
                DeepFace.extract_faces(img_path=crop, enforce_detection=True)
            except ValueError:
                return "Aucun visage détecté : regardez la caméra."
            except Exception as e:
                log.warning("Contrôle visage: %s", e)
        return None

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
        color = (0, 0, 255) if name in ("Inconnu", SPOOF_EVENT) else (0, 255, 0)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        (w, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        cv2.rectangle(img, (x1, y1 - 25), (x1 + w, y1), color, -1)
        cv2.putText(img, text, (x1, y1 - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
