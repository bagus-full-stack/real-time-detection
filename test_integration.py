"""Test avec les vraies dépendances (Qt offscreen, YOLO, DeepFace). Lancer dans Docker."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import numpy as np
from PyQt6.QtWidgets import QApplication
import main

app = QApplication([])
assert main.DEEPFACE_AVAILABLE, "DeepFace non importable"

# YOLO réel sur une image vide
t = main.YoloThread()
res = t.model(np.zeros((480, 640, 3), dtype=np.uint8), verbose=False)
assert len(res) == 1
print("ok yolo")

# Pas de visage connu : DeepFace n'est pas appelé, résultat "Inconnu"
t.enable_analysis = False
t.pending_ids.add(7)
t.process_new_face(np.zeros((50, 50, 3), dtype=np.uint8), 7, t.generation)
assert t.known_names == {7: "Inconnu"} and 7 not in t.pending_ids
print("ok process_new_face")

# Fenêtre + démarrage sans caméra : doit s'arrêter proprement
w = main.MainWindow()
w.consented = True
msgs = []
w.start_video()
w.thread.log_signal.connect(msgs.append)
w.thread.wait(10000)
assert not w.thread.isRunning()
w.stop_video()
print("ok sans caméra")
