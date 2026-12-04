"""Dépendances lourdes (cv2, YOLO, DeepFace) : vraies si installées (image Docker), sinon simulées."""
import os
import sys
import types

os.environ["APP_ENV"] = "dev"
os.environ["API_KEY"] = "secret"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Any(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {"__init__": lambda self, *a, **k: None})


try:
    import cv2, ultralytics, deepface  # noqa: E401,F401
    REAL_LIBS = True
except ImportError:
    REAL_LIBS = False
    for m in ("cv2", "ultralytics", "deepface"):
        sys.modules[m] = _Any(m)
    sys.modules["cv2"].imwrite = lambda path, img: open(path, "wb").close() or True
    sys.modules["deepface"].DeepFace = object
