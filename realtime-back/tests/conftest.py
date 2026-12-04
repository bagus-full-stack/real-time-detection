"""Les dépendances lourdes (cv2, YOLO, DeepFace) sont simulées : les tests visent notre logique."""
import os
import sys
import types

os.environ["APP_ENV"] = "dev"
os.environ["API_KEY"] = "secret"


class _Any(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {"__init__": lambda self, *a, **k: None})


for m in ("cv2", "ultralytics", "deepface"):
    sys.modules[m] = _Any(m)
sys.modules["cv2"].imwrite = lambda path, img: open(path, "wb").close() or True
sys.modules["cv2"].CAP_DSHOW = sys.modules["cv2"].CAP_ANY = 0
sys.modules["deepface"].DeepFace = object
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
