import sys
import os
import cv2
import numpy as np
import glob
import csv
import datetime
import time
import logging
import threading
import shutil
from concurrent.futures import ThreadPoolExecutor
from ultralytics import YOLO
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QInputDialog, QMessageBox, QGroupBox, QCheckBox,
                             QFrame, QPushButton, QDialog, QScrollArea, QGridLayout, QLineEdit)
from PyQt6.QtGui import QImage, QPixmap, QIcon
from PyQt6.QtCore import QThread, pyqtSignal, Qt, QTimer

# --- CONFIGURATION INITIALE ---
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

# Tentative d'import de DeepFace
try:
    from deepface import DeepFace

    DEEPFACE_AVAILABLE = True
except ImportError:
    DEEPFACE_AVAILABLE = False
    print("❌ ERREUR : DeepFace manquant. Lancez : pip install deepface tf-keras")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("realTimeDetection")

# Chemins ancrés sur le script (pas sur le dossier de lancement)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FACES_DIR = os.path.join(BASE_DIR, "visages_connus")
MODELS_DIR = os.path.join(BASE_DIR, "modeles")
LOGS_DIR = os.path.join(BASE_DIR, "logs")

RETENTION_DAYS = 30            # RGPD : durée de conservation des logs/captures
CSV_MAX_BYTES = 1_000_000      # rotation du CSV au-delà
FACE_DISTANCE_THRESHOLD = 0.30  # cosine Facenet512 : plus bas = plus strict
MAX_FPS = 30
# Windows : DirectShow ; ailleurs : backend par défaut
CAM_BACKEND = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY


def clean_name(name):
    """Nom de fichier sûr ; chaîne vide si rien d'exploitable."""
    return "".join(c for c in name if c.isalnum() or c in (' ', '-', '_')).strip()


EMOTION_FR = {
    "angry": "Colère", "disgust": "Dégoût", "fear": "Peur",
    "happy": "Joyeux", "sad": "Triste", "surprise": "Surpris",
    "neutral": "Neutre"
}


# =========================================================================
# 1. FENÊTRE GALERIE (GESTION DE LA BASE DE DONNÉES)
# =========================================================================
class GalleryWindow(QDialog):
    def __init__(self, faces_folder, parent=None):
        super().__init__(parent)
        self.faces_folder = faces_folder
        self.setWindowTitle("Galerie des Visages - Gestion")
        self.resize(900, 600)
        self.layout = QVBoxLayout(self)

        # Titre
        self.layout.addWidget(QLabel("<h2>Base de données des visages</h2>"))
        self.layout.addWidget(QLabel("Modifiez les noms ou supprimez les erreurs. Fermez pour appliquer."))

        # Zone de défilement pour les photos
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.grid = QGridLayout(self.scroll_content)
        self.scroll.setWidget(self.scroll_content)
        self.layout.addWidget(self.scroll)

        self.load_images()

    def load_images(self):
        # Nettoyer la grille actuelle
        for i in reversed(range(self.grid.count())):
            self.grid.itemAt(i).widget().setParent(None)

        # Lister les images jpg/png
        extensions = ['*.jpg', '*.jpeg', '*.png']
        files = []
        for ext in extensions:
            files.extend(glob.glob(os.path.join(self.faces_folder, ext)))

        # Affichage en grille (4 colonnes)
        row, col = 0, 0
        for filepath in files:
            filename = os.path.basename(filepath)
            name_only = os.path.splitext(filename)[0]

            # Carte (Container) pour chaque visage
            card = QGroupBox()
            card_layout = QVBoxLayout(card)

            # Image
            lbl_img = QLabel()
            pix = QPixmap(filepath)
            if not pix.isNull():
                lbl_img.setPixmap(pix.scaled(150, 150, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
            lbl_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card_layout.addWidget(lbl_img)

            # Label Nom
            lbl_name = QLabel(f"<b>{name_only}</b>")
            lbl_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
            card_layout.addWidget(lbl_name)

            # Boutons Actions
            btn_layout = QHBoxLayout()

            btn_rename = QPushButton("Renommer")
            btn_rename.setStyleSheet("background-color: #ffc107; color: black;")
            btn_rename.clicked.connect(lambda checked, f=filepath, n=name_only: self.rename_face(f, n))

            btn_del = QPushButton("X")
            btn_del.setStyleSheet("background-color: #dc3545; color: white; font-weight: bold; max-width: 30px;")
            btn_del.clicked.connect(lambda checked, f=filepath: self.delete_face(f))

            btn_layout.addWidget(btn_rename)
            btn_layout.addWidget(btn_del)
            card_layout.addLayout(btn_layout)

            self.grid.addWidget(card, row, col)
            col += 1
            if col > 3:  # 4 colonnes
                col = 0
                row += 1

    def rename_face(self, filepath, old_name):
        new_name, ok = QInputDialog.getText(self, "Renommer", f"Nouveau nom pour {old_name}:", text=old_name)
        if ok and new_name and new_name != old_name:
            safe = clean_name(new_name)
            if not safe:
                QMessageBox.warning(self, "Erreur", "Nom invalide.")
                return
            new_path = os.path.join(self.faces_folder, f"{safe}.jpg")
            if os.path.exists(new_path):
                QMessageBox.warning(self, "Erreur", f"« {safe} » existe déjà.")
                return
            try:
                os.rename(filepath, new_path)
                self.load_images()  # Recharger la vue
            except OSError as e:
                QMessageBox.warning(self, "Erreur", f"Impossible de renommer: {e}")

    def delete_face(self, filepath):
        reply = QMessageBox.question(self, "Confirmer", "Supprimer définitivement ce visage ?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try:
                os.remove(filepath)
                self.load_images()
            except OSError as e:
                QMessageBox.warning(self, "Erreur", f"Impossible de supprimer: {e}")


# =========================================================================
# 2. WORKER (IA + LOGGING)
# =========================================================================
class YoloThread(QThread):
    change_pixmap_signal = pyqtSignal(np.ndarray)
    update_stats_signal = pyqtSignal(dict)
    face_saved_signal = pyqtSignal(str)
    log_signal = pyqtSignal(str)  # Signal pour info dans la barre de statut

    def __init__(self):
        super().__init__()
        self._run_flag = True
        self.conf_threshold = 0.5
        self.enable_tracking = False
        self.enable_face_rec = False
        self.enable_analysis = False  # minimisation des données : âge/émotion sur demande

        # --- GESTION DES DOSSIERS ---
        self.model_folder = MODELS_DIR
        self.faces_folder = FACES_DIR
        self.logs_folder = LOGS_DIR
        self.logs_img_folder = os.path.join(self.logs_folder, "captures")

        for folder in [self.model_folder, self.faces_folder, self.logs_folder, self.logs_img_folder]:
            if not os.path.exists(folder): os.makedirs(folder)

        # Fichier CSV
        self.csv_file = os.path.join(self.logs_folder, "historique.csv")
        if not os.path.exists(self.csv_file):
            with open(self.csv_file, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["Date", "Heure", "Nom", "Details", "Image_Preuve"])

        self.purge_old_logs()

        # Chargement YOLO
        self.current_model_name = "yolo11n.pt"
        self.model = self.load_model(self.current_model_name)
        self.model_needs_reload = False

        # --- MEMOIRE & LOGS ---
        self.known_names = {}
        self.known_details = {}
        self.pending_capture_name = None

        # Dictionnaire pour le "Cooldown" des logs (éviter de spammer le CSV)
        # Format: { "Nom": timestamp_dernier_log }
        self.last_logged = {}
        self.log_cooldown = 30  # Secondes entre deux logs de la même personne

        self.use_hd = False
        self.resolution_needs_update = False

        # DeepFace est lent : worker dédié pour ne pas figer le flux caméra
        self.lock = threading.RLock()
        self.pending_ids = set()
        self.generation = 0  # incrémenté par reset_memory : invalide les résultats en vol
        self.executor = ThreadPoolExecutor(max_workers=1)

    def purge_old_logs(self):
        """Rétention : supprime captures/CSV archivés trop vieux, archive le CSV trop gros."""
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
                with open(self.csv_file, 'w', newline='', encoding='utf-8') as f:
                    csv.writer(f).writerow(["Date", "Heure", "Nom", "Details", "Image_Preuve"])
        except OSError as e:
            log.warning("Rotation CSV impossible: %s", e)

    def load_model(self, model_filename):
        path = os.path.join(self.model_folder, model_filename)
        target = path if os.path.exists(path) else model_filename
        try:
            return YOLO(target)
        except Exception as e:
            log.error("Erreur chargement modèle : %s", e)
            return YOLO(model_filename)

    def run(self):
        cap = cv2.VideoCapture(0, CAM_BACKEND)
        if not cap.isOpened():
            log.error("Caméra introuvable ou occupée")
            self.log_signal.emit("❌ Caméra introuvable ou occupée")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        frame_interval = 1.0 / MAX_FPS
        failures = 0

        while self._run_flag:
            t0 = time.time()
            # Gestion Résolution / Modèle
            if self.resolution_needs_update:
                w, h = (1280, 720) if self.use_hd else (640, 480)
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, w);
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
                    self.log_signal.emit("❌ Flux caméra perdu")
                    break
                self.msleep(50)
                continue
            failures = 0
            if ret:
                # --- DETECTION ---
                if self.enable_tracking:
                    results = self.model.track(frame, persist=True, conf=self.conf_threshold, verbose=False)
                else:
                    results = self.model(frame, conf=self.conf_threshold, verbose=False)

                result = results[0]
                annotated_frame = result.plot()

                # --- CAPTURE MANUELLE ---
                if self.pending_capture_name and result.boxes:
                    try:
                        best_box = max(result.boxes,
                                       key=lambda b: (b.xyxy[0][2] - b.xyxy[0][0]) * (b.xyxy[0][3] - b.xyxy[0][1]))
                        if self.model.names[int(best_box.cls[0])] == "person":
                            if self.save_new_face(frame, best_box, self.pending_capture_name):
                                self.face_saved_signal.emit(self.pending_capture_name)
                                self.pending_capture_name = None
                                self.reset_memory()
                    except Exception as e:
                        log.warning("Capture manuelle échouée: %s", e)

                # --- RECONNAISSANCE & LOGGING ---
                stats = {}
                do_face_stuff = (self.enable_tracking and DEEPFACE_AVAILABLE
                                 and "pose" not in self.current_model_name)

                if result.boxes:
                    for box in result.boxes:
                        cls_id = int(box.cls[0])
                        cls_name = self.model.names[cls_id]
                        stats[cls_name] = stats.get(cls_name, 0) + 1

                        if do_face_stuff and cls_name == "person" and box.id is not None:
                            track_id = int(box.id[0])

                            # 1. Identifier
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

                            # 2. Afficher & Logger
                            with self.lock:
                                name = self.known_names.get(track_id)
                                details = self.known_details.get(track_id, "")
                            if name is not None:

                                # LOG AUTOMATIQUE
                                self.check_and_log(frame, box, name, details)

                                full_label = f"{name} {details}"
                                self.draw_custom_label(annotated_frame, box, full_label, name)

                if "pose" in self.current_model_name and result.keypoints is not None:
                    stats["Squelettes"] = len(result.keypoints)

                self.update_stats_signal.emit(stats)
                self.change_pixmap_signal.emit(annotated_frame)

            sleep_ms = int((frame_interval - (time.time() - t0)) * 1000)
            if sleep_ms > 0:
                self.msleep(sleep_ms)

        cap.release()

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
                        path = dfs[0].iloc[0]['identity']
                        found_name = os.path.splitext(os.path.basename(path))[0].capitalize()
                except ValueError:
                    pass  # aucun visage détectable : reste Inconnu
                except Exception as e:
                    log.warning("DeepFace.find: %s", e)

            details = ""
            if self.enable_analysis:
                try:
                    objs = DeepFace.analyze(img_path=crop, actions=['age', 'gender', 'emotion'],
                                            enforce_detection=False, silent=True)
                    if objs:
                        res = objs[0]
                        emo = EMOTION_FR.get(res['dominant_emotion'], res['dominant_emotion'])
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
        """Gère l'écriture dans le CSV et la sauvegarde photo avec Cooldown"""
        now = datetime.datetime.now()
        timestamp = now.timestamp()

        # Si déjà loggé récemment, on ignore
        with self.lock:
            if timestamp - self.last_logged.get(name, 0) < self.log_cooldown:
                return
            self.last_logged[name] = timestamp

        # Sauvegarde Photo Preuve
        filename = f"{now.strftime('%Y%m%d_%H%M%S')}_{clean_name(name) or 'x'}.jpg"
        filepath = os.path.join(self.logs_img_folder, filename)

        # On sauvegarde le crop (ou toute la frame si vous préférez)
        crop = self.get_crop(full_frame, box)
        if crop.size > 0:
            cv2.imwrite(filepath, crop)

        # Écriture CSV
        try:
            with open(self.csv_file, 'a', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow([
                    now.strftime("%Y-%m-%d"),
                    now.strftime("%H:%M:%S"),
                    name,
                    details,
                    filename
                ])
            self.log_signal.emit(f"📝 Log: {name} détecté et enregistré.")
        except OSError as e:
            log.error("Erreur log CSV: %s", e)

    def save_new_face(self, full_frame, box, name):
        crop = self.get_crop(full_frame, box)
        if crop.size == 0: return False
        safe = clean_name(name)
        if not safe: return False
        path = os.path.join(self.faces_folder, f"{safe}.jpg")
        try:
            if not cv2.imwrite(path, crop):
                return False
            self.force_deepface_reload()  # Important
            return True
        except Exception as e:
            log.error("save_new_face: %s", e)
            return False

    def force_deepface_reload(self):
        # Supprime les .pkl pour forcer DeepFace à re-scanner
        for pkl in glob.glob(os.path.join(self.faces_folder, "*.pkl")):
            try:
                os.remove(pkl)
            except OSError as e:
                log.warning("Suppression %s: %s", pkl, e)

    def get_crop(self, frame, box, head_only=False):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        if head_only:  # le visage est dans le tiers haut de la silhouette
            y2 = y1 + (y2 - y1) // 3
        h, w, _ = frame.shape
        pad_x, pad_y = int((x2 - x1) * 0.05), int((y2 - y1) * 0.05)
        return frame[max(0, y1 - pad_y):min(h, y2 + pad_y), max(0, x1 - pad_x):min(w, x2 + pad_x)]

    def draw_custom_label(self, img, box, text, name):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        color = (0, 255, 0) if name != "Inconnu" else (0, 0, 255)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        cv2.rectangle(img, (x1, y1 - 25), (x1 + w, y1), color, -1)
        cv2.putText(img, text, (x1, y1 - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

    def reset_memory(self):
        with self.lock:
            self.generation += 1
            self.pending_ids.clear()
            self.known_names.clear()
            self.known_details.clear()
            self.last_logged.clear()

    def request_capture(self, name):
        self.pending_capture_name = name

    def set_tracking(self, state):
        self.enable_tracking = state; (self.reset_memory() if not state else None)

    def set_face_rec(self, state):
        self.enable_face_rec = state; (self.reset_memory() if state else None)

    def set_quality(self, is_hd):
        self.use_hd = is_hd; self.resolution_needs_update = True

    def set_model(self, model_name):
        if model_name != self.current_model_name: self.current_model_name = model_name; self.model_needs_reload = True

    def snapshot_names(self):
        with self.lock:
            return dict(self.known_names)

    def stop(self):
        self._run_flag = False
        if not self.wait(5000):
            log.error("Thread caméra non arrêté après 5 s")
        self.executor.shutdown(wait=False, cancel_futures=True)


# =========================================================================
# 3. INTERFACE PRINCIPALE
# =========================================================================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("YOLOv11 - Suite Sécurité Pro")
        self.resize(1250, 800)
        self.thread = None
        self.consented = False
        self.init_ui()
        self.create_menu()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)

        # A. VIDEO
        video_container = QWidget()
        video_layout = QVBoxLayout(video_container)
        self.image_label = QLabel("Système en attente...\nFichier -> Démarrer")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("background-color: #1a1a1a; color: #666; border-radius: 8px;")
        self.image_label.setMinimumSize(800, 600)
        video_layout.addWidget(self.image_label)
        main_layout.addWidget(video_container, stretch=3)

        # B. CONTROLES
        controls_group = QGroupBox("Centre de Contrôle")
        controls_layout = QVBoxLayout()

        # Checkboxes
        self.chk_tracking = QCheckBox("Tracking (IDs)")
        self.chk_tracking.setChecked(True)
        self.chk_tracking.toggled.connect(self.toggle_tracking)
        controls_layout.addWidget(self.chk_tracking)

        self.chk_face = QCheckBox("Reconnaissance Faciale")
        self.chk_face.toggled.connect(self.toggle_face)
        if not DEEPFACE_AVAILABLE:
            self.chk_face.setEnabled(False)
            self.chk_face.setText("DeepFace Manquant")
        controls_layout.addWidget(self.chk_face)

        controls_layout.addSpacing(10)

        # Qualité
        self.btn_quality = QPushButton("Qualité: SD (Fluide)")
        self.btn_quality.setCheckable(True)
        self.btn_quality.setStyleSheet("QPushButton:checked { background-color: #d63384; color: white; }")
        self.btn_quality.toggled.connect(self.toggle_quality)
        self.btn_quality.setEnabled(False)
        controls_layout.addWidget(self.btn_quality)

        line = QFrame();
        line.setFrameShape(QFrame.Shape.HLine);
        controls_layout.addWidget(line)

        # Gestion Base de Données
        self.btn_add_face = QPushButton("📸 Ajouter Inconnu")
        self.btn_add_face.setStyleSheet("background-color: #007bff; color: white; padding: 8px; font-weight: bold;")
        self.btn_add_face.clicked.connect(self.ask_name_for_face)
        self.btn_add_face.setEnabled(False)
        controls_layout.addWidget(self.btn_add_face)

        self.btn_gallery = QPushButton("📂 Ouvrir Galerie / Logs")
        self.btn_gallery.clicked.connect(self.open_gallery)
        controls_layout.addWidget(self.btn_gallery)

        controls_layout.addSpacing(15)

        # Stats
        self.stats_label = QLabel("Initialisation...")
        self.stats_label.setStyleSheet("font-family: Consolas; font-size: 11px; color: #333;")
        self.stats_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        controls_layout.addWidget(self.stats_label)

        controls_layout.addStretch()
        controls_group.setLayout(controls_layout)
        main_layout.addWidget(controls_group, stretch=1)

    def create_menu(self):
        menu = self.menuBar()
        file_m = menu.addMenu("&Fichier")
        file_m.addAction("Démarrer", self.start_video)
        file_m.addAction("Arrêter", self.stop_video)
        file_m.addAction("Quitter", self.close)

        mode_m = menu.addMenu("&Modèles")
        mode_m.addAction("Detection Objets", lambda: self.change_model("yolo11n.pt"))
        mode_m.addAction("Squelettes (Pose)", lambda: self.change_model("yolo11n-pose.pt"))

    # --- LOGIQUE ---
    def start_video(self):
        if self.thread is None:
            if not self.consented:
                ok = QMessageBox.question(
                    self, "Données personnelles",
                    f"Ce système filme et peut reconnaître des personnes (données biométriques).\n"
                    f"Les journaux et captures sont conservés {RETENTION_DAYS} jours puis supprimés.\n\n"
                    "Confirmez-vous que les personnes filmées sont informées et ont consenti ?")
                if ok != QMessageBox.StandardButton.Yes:
                    return
                self.consented = True
            self.thread = YoloThread()
            self.thread.change_pixmap_signal.connect(self.update_image)
            self.thread.update_stats_signal.connect(self.update_stats)
            self.thread.face_saved_signal.connect(self.on_face_saved)
            self.thread.log_signal.connect(self.update_status)  # Logs dans la barre status

            self.thread.set_tracking(self.chk_tracking.isChecked())
            self.thread.set_face_rec(self.chk_face.isChecked())

            self.thread.start()
            self.btn_add_face.setEnabled(True)
            self.btn_quality.setEnabled(True)
            self.update_status("Système Actif - Enregistrement Logs activé")

    def stop_video(self):
        if self.thread:
            self.thread.stop()
            self.thread = None
            self.image_label.clear()
            self.image_label.setText("Pause")
            self.btn_add_face.setEnabled(False)
            self.btn_quality.setEnabled(False)
            self.update_status("Système Arrêté")

    def open_gallery(self):
        # On ouvre la galerie
        folder = FACES_DIR
        os.makedirs(folder, exist_ok=True)

        dialog = GalleryWindow(folder, self)
        dialog.exec()

        # Quand on ferme la galerie, on force le thread à vider son cache
        # pour prendre en compte les renommages/suppressions
        if self.thread:
            self.thread.force_deepface_reload()
            self.thread.reset_memory()
            self.update_status("Base de données rechargée suite fermeture galerie.")

    def toggle_tracking(self, checked):
        if self.thread: self.thread.set_tracking(checked)
        if not checked and self.chk_face.isChecked(): self.chk_face.setChecked(False)

    def toggle_face(self, checked):
        if checked and not self.chk_tracking.isChecked(): self.chk_tracking.setChecked(True)
        if self.thread: self.thread.set_face_rec(checked)

    def toggle_quality(self, checked):
        if not self.thread: return
        txt = "Qualité: HD (Lent)" if checked else "Qualité: SD (Fluide)"
        self.btn_quality.setText(txt)
        self.thread.set_quality(checked)

    def change_model(self, name):
        if self.thread: self.thread.set_model(name)

    def ask_name_for_face(self):
        if not self.thread or not self.thread.isRunning(): return
        name, ok = QInputDialog.getText(self, "Ajout Rapide", "Nom de la personne devant la caméra :")
        if ok and clean_name(name):
            self.thread.request_capture(name)
            self.update_status(f"En attente de capture pour {name}...")

    def on_face_saved(self, name):
        QMessageBox.information(self, "Succès", f"{name} ajouté !")
        self.update_status(f"{name} enregistré dans la base.")

    def update_status(self, msg):
        self.statusBar().showMessage(msg)

    def update_image(self, cv_img):
        rgb = cv2.cvtColor(cv_img, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qt_img = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
        self.image_label.setPixmap(QPixmap.fromImage(qt_img).scaled(
            self.image_label.width(), self.image_label.height(), Qt.AspectRatioMode.KeepAspectRatio))

    def update_stats(self, stats):
        if not stats: return
        txt = "<b>MONITORING :</b><br><hr>"
        names = self.thread.snapshot_names() if self.thread else {}
        if names:
            txt += "<b>Personnes :</b><br>"
            for tid, name in names.items():
                col = "green" if name != "Inconnu" else "red"
                txt += f"<span style='color:{col}'>• {name}</span><br>"
            txt += "<hr>"
        for k, v in stats.items():
            txt += f"{k}: <b>{v}</b><br>"
        self.stats_label.setText(txt)

    def closeEvent(self, event):
        self.stop_video()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())