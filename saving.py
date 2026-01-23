import sys
import os

# --- 1. CONFIGURATION ENVIRONNEMENT (A faire AVANT les imports lourds) ---
# Masque les logs d'information TensorFlow (laisse les erreurs graves)
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

import cv2
import numpy as np
import glob
from ultralytics import YOLO
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QInputDialog, QMessageBox, QGroupBox, QCheckBox,
                             QFrame, QPushButton)
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtCore import QThread, pyqtSignal, Qt

# Tentative d'import de DeepFace
try:
    from deepface import DeepFace

    DEEPFACE_AVAILABLE = True
except ImportError:
    DEEPFACE_AVAILABLE = False
    print("❌ ERREUR : DeepFace manquant. Lancez : pip install deepface tf-keras")

# Dictionnaire de traduction des émotions
EMOTION_FR = {
    "angry": "Colère", "disgust": "Dégoût", "fear": "Peur",
    "happy": "Joyeux", "sad": "Triste", "surprise": "Surpris",
    "neutral": "Neutre"
}


# -------------------------------------------------------------------------
# 2. LE WORKER (THREAD INTELLIGENT)
# -------------------------------------------------------------------------
class YoloThread(QThread):
    change_pixmap_signal = pyqtSignal(np.ndarray)
    update_stats_signal = pyqtSignal(dict)
    face_saved_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._run_flag = True
        self.conf_threshold = 0.5
        self.enable_tracking = False
        self.enable_face_rec = False
        self.enable_analysis = True

        # Gestion des dossiers
        self.model_folder = "modeles"
        if not os.path.exists(self.model_folder): os.makedirs(self.model_folder)

        self.faces_folder = "visages_connus"
        if not os.path.exists(self.faces_folder): os.makedirs(self.faces_folder)

        # Chargement YOLO
        self.current_model_name = "yolo11n.pt"
        self.model = self.load_model(self.current_model_name)
        self.model_needs_reload = False

        # Mémoire
        self.known_names = {}
        self.known_details = {}
        self.pending_capture_name = None

        # Qualité Vidéo
        self.use_hd = False
        self.resolution_needs_update = False

    def load_model(self, model_filename):
        path = os.path.join(self.model_folder, model_filename)
        target = path if os.path.exists(path) else model_filename
        try:
            return YOLO(target)
        except Exception as e:
            print(f"Erreur chargement modèle : {e}")
            return YOLO(model_filename)

    def run(self):
        # Utilisation de CAP_DSHOW pour une meilleure compatibilité Windows
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)

        # Démarrage en SD (640x480) pour la fluidité
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

        while self._run_flag:
            # A. Changement de Résolution dynamique
            if self.resolution_needs_update:
                if self.use_hd:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                else:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                self.resolution_needs_update = False

            # B. Changement de Modèle dynamique
            if self.model_needs_reload:
                self.model = self.load_model(self.current_model_name)
                self.reset_memory()
                self.model_needs_reload = False

            ret, frame = cap.read()
            if ret:
                # C. Détection YOLO
                if self.enable_tracking:
                    results = self.model.track(frame, persist=True, conf=self.conf_threshold, verbose=False)
                else:
                    results = self.model(frame, conf=self.conf_threshold, verbose=False)

                result = results[0]
                annotated_frame = result.plot()

                # D. Logique d'Enregistrement de Visage (PRIORITÉ MAX)
                if self.pending_capture_name and result.boxes:
                    try:
                        # Trouver le plus grand visage (le plus proche)
                        best_box = max(result.boxes,
                                       key=lambda b: (b.xyxy[0][2] - b.xyxy[0][0]) * (b.xyxy[0][3] - b.xyxy[0][1]))

                        # Vérifier que c'est une personne
                        cls_id = int(best_box.cls[0])
                        if self.model.names[cls_id] == "person":
                            success = self.save_new_face(frame, best_box, self.pending_capture_name)
                            if success:
                                self.face_saved_signal.emit(self.pending_capture_name)
                                self.pending_capture_name = None
                                self.reset_memory()  # Reset pour forcer la re-analyse immédiate
                    except Exception as e:
                        print(f"Erreur capture : {e}")

                # E. Logique de Reconnaissance & Analyse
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

                            # Si ID inconnu, on lance l'analyse
                            if self.enable_face_rec and track_id not in self.known_names:
                                self.process_new_face(frame, box, track_id)

                            # Si ID connu, on affiche les infos
                            if track_id in self.known_names:
                                name = self.known_names[track_id]
                                details = self.known_details.get(track_id, "")
                                full_label = f"{name} {details}"
                                self.draw_custom_label(annotated_frame, box, full_label, name)

                if "pose" in self.current_model_name and result.keypoints is not None:
                    stats["Squelettes"] = len(result.keypoints)

                self.update_stats_signal.emit(stats)
                self.change_pixmap_signal.emit(annotated_frame)

        cap.release()

    def set_quality(self, is_hd):
        self.use_hd = is_hd
        self.resolution_needs_update = True

    def process_new_face(self, full_frame, box, track_id):
        """Identification (Facenet512) + Analyse (Age/Genre)"""
        crop = self.get_crop(full_frame, box)
        if crop.size == 0: return

        found_name = "Inconnu"
        # 1. Identification
        if os.listdir(self.faces_folder):
            try:
                dfs = DeepFace.find(img_path=crop, db_path=self.faces_folder,
                                    model_name="Facenet512",  # Modèle précis
                                    distance_metric="cosine",
                                    enforce_detection=False, silent=True)
                if len(dfs) > 0 and not dfs[0].empty:
                    path = dfs[0].iloc[0]['identity']
                    found_name = os.path.splitext(os.path.basename(path))[0].capitalize()
            except:
                pass

        self.known_names[track_id] = found_name

        # 2. Analyse (Age/Genre/Emotion)
        details = ""
        if self.enable_analysis:
            try:
                objs = DeepFace.analyze(img_path=crop, actions=['age', 'gender', 'emotion'],
                                        enforce_detection=False, silent=True)
                if objs:
                    res = objs[0]
                    age = res['age']
                    gender = "H" if res['dominant_gender'] == "Man" else "F"
                    emo = EMOTION_FR.get(res['dominant_emotion'], res['dominant_emotion'])
                    details = f"({gender}, {age}a, {emo})"
            except:
                pass

        self.known_details[track_id] = details

    def save_new_face(self, full_frame, box, name):
        """Sauvegarde l'image et vide le cache DeepFace"""
        crop = self.get_crop(full_frame, box)
        if crop.size == 0: return False

        clean_name = "".join([c for c in name if c.isalnum() or c in (' ', '-', '_')]).strip()
        path = os.path.join(self.faces_folder, f"{clean_name}.jpg")

        try:
            cv2.imwrite(path, crop)
            # Suppression des fichiers .pkl pour forcer la mise à jour de la DB
            for pkl in glob.glob(os.path.join(self.faces_folder, "*.pkl")):
                os.remove(pkl)
            return True
        except:
            return False

    def get_crop(self, frame, box):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        h, w, _ = frame.shape
        pad_x, pad_y = int((x2 - x1) * 0.05), int((y2 - y1) * 0.05)  # Marge 5%
        return frame[max(0, y1 - pad_y):min(h, y2 + pad_y), max(0, x1 - pad_x):min(w, x2 + pad_x)]

    def draw_custom_label(self, img, box, text, name):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        color = (0, 255, 0) if name != "Inconnu" else (0, 0, 255)

        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        cv2.rectangle(img, (x1, y1 - 25), (x1 + w, y1), color, -1)
        cv2.putText(img, text, (x1, y1 - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

    def reset_memory(self):
        self.known_names.clear()
        self.known_details.clear()

    def request_capture(self, name):
        self.pending_capture_name = name

    def set_tracking(self, state):
        self.enable_tracking = state; (self.reset_memory() if not state else None)

    def set_face_rec(self, state):
        self.enable_face_rec = state; (self.reset_memory() if state else None)

    def set_model(self, model_name):
        if model_name != self.current_model_name: self.current_model_name = model_name; self.model_needs_reload = True

    def stop(self):
        self._run_flag = False; self.wait()


# -------------------------------------------------------------------------
# 3. L'INTERFACE GRAPHIQUE (UI)
# -------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("YOLOv11 - Suite de Sécurité Avancée")
        self.resize(1200, 800)
        self.thread = None
        self.init_ui()
        self.create_menu()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)

        # Zone Vidéo
        video_container = QWidget()
        video_layout = QVBoxLayout(video_container)
        self.image_label = QLabel("Flux vidéo arrêté.\nFichier -> Démarrer")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("background-color: #111; color: #888; border-radius: 8px;")
        self.image_label.setMinimumSize(800, 600)
        video_layout.addWidget(self.image_label)
        main_layout.addWidget(video_container, stretch=3)

        # Zone Contrôles
        controls_group = QGroupBox("Panneau de Contrôle")
        controls_layout = QVBoxLayout()

        # Checkboxes
        self.chk_tracking = QCheckBox("Activer Tracking (ID)")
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

        # Bouton Qualité
        self.btn_quality = QPushButton("Qualité: SD (Rapide)")
        self.btn_quality.setCheckable(True)
        self.btn_quality.setStyleSheet("""
            QPushButton { background-color: #444; color: white; padding: 6px; border-radius: 4px; }
            QPushButton:checked { background-color: #d63384; border: 1px solid white; }
        """)
        self.btn_quality.toggled.connect(self.toggle_quality)
        self.btn_quality.setEnabled(False)
        controls_layout.addWidget(self.btn_quality)

        line = QFrame();
        line.setFrameShape(QFrame.Shape.HLine);
        controls_layout.addWidget(line)

        # Bouton Ajout Visage
        self.btn_add_face = QPushButton("📸 Enregistrer Inconnu")
        self.btn_add_face.setStyleSheet("""
            QPushButton { background-color: #007bff; color: white; padding: 10px; border-radius: 5px; font-weight: bold; }
            QPushButton:hover { background-color: #0056b3; }
        """)
        self.btn_add_face.clicked.connect(self.ask_name_for_face)
        self.btn_add_face.setEnabled(False)
        controls_layout.addWidget(self.btn_add_face)

        controls_layout.addSpacing(15)

        # Stats Label
        self.stats_label = QLabel("En attente...")
        self.stats_label.setStyleSheet("font-family: Consolas; font-size: 12px; color: #333;")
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
        mode_m.addAction("Détection Objets", lambda: self.change_model("yolo11n.pt"))
        mode_m.addAction("Pose / Squelettes", lambda: self.change_model("yolo11n-pose.pt"))

    # --- SLOTS (ACTIONS) ---
    def start_video(self):
        if self.thread is None:
            self.thread = YoloThread()
            self.thread.change_pixmap_signal.connect(self.update_image)
            self.thread.update_stats_signal.connect(self.update_stats)
            self.thread.face_saved_signal.connect(self.on_face_saved)

            self.thread.set_tracking(self.chk_tracking.isChecked())
            self.thread.set_face_rec(self.chk_face.isChecked())

            self.thread.start()
            self.btn_add_face.setEnabled(True)
            self.btn_quality.setEnabled(True)
            self.statusBar().showMessage("Caméra active")

    def stop_video(self):
        if self.thread:
            self.thread.stop()
            self.thread = None
            self.image_label.clear()
            self.image_label.setText("Pause")
            self.btn_add_face.setEnabled(False)
            self.btn_quality.setEnabled(False)
            self.statusBar().showMessage("Arrêté")

    def toggle_tracking(self, checked):
        if self.thread: self.thread.set_tracking(checked)
        if not checked and self.chk_face.isChecked(): self.chk_face.setChecked(False)

    def toggle_face(self, checked):
        if checked and not self.chk_tracking.isChecked(): self.chk_tracking.setChecked(True)
        if self.thread: self.thread.set_face_rec(checked)

    def toggle_quality(self, checked):
        if not self.thread: return
        if checked:
            self.btn_quality.setText("Qualité: HD (Lent)")
            self.thread.set_quality(True)
        else:
            self.btn_quality.setText("Qualité: SD (Rapide)")
            self.thread.set_quality(False)

    def change_model(self, name):
        if self.thread: self.thread.set_model(name)

    def ask_name_for_face(self):
        if not self.thread or not self.thread.isRunning(): return
        name, ok = QInputDialog.getText(self, "Ajout", "Nom de la personne principale à l'écran :")
        if ok and name:
            self.thread.request_capture(name)
            self.statusBar().showMessage(f"En attente de capture pour {name}...")

    def on_face_saved(self, name):
        QMessageBox.information(self, "Succès", f"{name} a été ajouté(e) !")
        self.statusBar().showMessage(f"Base à jour : {name}")

    def update_image(self, cv_img):
        rgb = cv2.cvtColor(cv_img, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qt_img = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
        self.image_label.setPixmap(QPixmap.fromImage(qt_img).scaled(
            self.image_label.width(), self.image_label.height(), Qt.AspectRatioMode.KeepAspectRatio))

    def update_stats(self, stats):
        if not stats: return
        txt = "<b>EN DIRECT :</b><br><hr>"
        if self.thread and self.thread.known_names:
            txt += "<b>Identités :</b><br>"
            for tid, name in self.thread.known_names.items():
                det = self.thread.known_details.get(tid, "")
                col = "green" if name != "Inconnu" else "red"
                txt += f"<span style='color:{col}'>• {name}</span> <span style='font-size:10px; color:#555'>{det}</span><br>"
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