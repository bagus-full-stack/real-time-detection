# api/main.py
import csv
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from api.deps import ALLOWED_ORIGINS, check_config, limiter, verify_api_key
from core import faces
from core.detector import MODELS, RETENTION_DAYS, Detector

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = os.getenv("DATA_DIR", "./data")

_detector: Optional[Detector] = None


def get_detector() -> Detector:
    global _detector
    if _detector is None:
        _detector = Detector(DATA_DIR)
    return _detector


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_config()
    yield
    if _detector is not None:
        _detector.stop()


app = FastAPI(title="Real-time detection API", version="1.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["*"], allow_headers=["*"])

auth = [Depends(verify_api_key)]


# ── Modèles ───────────────────────────────────────────────────────────

class StartRequest(BaseModel):
    consent: bool  # les personnes filmées sont informées et ont consenti


class SettingsUpdate(BaseModel):
    tracking: Optional[bool] = None
    face_rec: Optional[bool] = None
    model: Optional[Literal["yolo11n.pt", "yolo11n-pose.pt"]] = None


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=50)


# ── Système ───────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/status", dependencies=auth)
def status(det: Detector = Depends(get_detector)):
    return {**det.status(), "retention_days": RETENTION_DAYS, "models": list(MODELS)}


@app.post("/camera/start", dependencies=auth)
def start(body: StartRequest, det: Detector = Depends(get_detector)):
    if not body.consent:
        raise HTTPException(400, "Consentement des personnes filmées requis.")
    det.start()
    return det.status()


@app.post("/camera/stop", dependencies=auth)
def stop(det: Detector = Depends(get_detector)):
    det.stop()
    return det.status()


@app.put("/settings", dependencies=auth)
def update_settings(body: SettingsUpdate, det: Detector = Depends(get_detector)):
    det.update_settings(**body.model_dump())
    return det.status()


MAX_FRAME_BYTES = 2_000_000


@app.post("/frame", dependencies=auth)
async def frame(request: Request, det: Detector = Depends(get_detector)):
    """Image JPEG du navigateur -> même image annotée."""
    if not det.running:
        raise HTTPException(409, "Caméra arrêtée.")
    data = await request.body()
    if len(data) > MAX_FRAME_BYTES:
        raise HTTPException(413, "Image trop volumineuse.")
    try:
        out = await run_in_threadpool(det.process_frame, data)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return Response(out, media_type="image/jpeg")


# ── Galerie ───────────────────────────────────────────────────────────

def _face_errors(fn, *args):
    try:
        return fn(*args)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "Visage introuvable.")
    except FileExistsError:
        raise HTTPException(409, "Ce nom existe déjà.")


@app.get("/faces", dependencies=auth)
def list_faces(det: Detector = Depends(get_detector)):
    return faces.list_faces(det.faces_folder)


@app.post("/faces/capture", dependencies=auth)
def capture_face(body: NameBody, det: Detector = Depends(get_detector)):
    if not det.running:
        raise HTTPException(409, "Caméra arrêtée.")
    if not faces.clean_name(body.name):
        raise HTTPException(422, "Nom invalide.")
    det.request_capture(body.name)
    return {"pending": body.name}


@app.get("/faces/{name}/image", dependencies=auth)
def face_image(name: str, det: Detector = Depends(get_detector)):
    return FileResponse(_face_errors(faces.face_path, det.faces_folder, name))


@app.patch("/faces/{name}", dependencies=auth)
def rename_face(name: str, body: NameBody, det: Detector = Depends(get_detector)):
    new = _face_errors(faces.rename_face, det.faces_folder, name, body.name)
    det.reload_faces()
    return {"name": new}


@app.delete("/faces/{name}", dependencies=auth, status_code=204)
def delete_face(name: str, det: Detector = Depends(get_detector)):
    _face_errors(faces.delete_face, det.faces_folder, name)
    det.reload_faces()


# ── Historique ────────────────────────────────────────────────────────

_CAPTURE_RE = re.compile(r"\d{8}_\d{6}_[\w \-]+\.jpg")


@app.get("/logs", dependencies=auth)
def list_logs(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
              det: Detector = Depends(get_detector)):
    with open(det.csv_file, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))[::-1]  # plus récent d'abord
    return {"total": len(rows), "items": rows[offset:offset + limit]}


@app.get("/logs/captures/{filename}", dependencies=auth)
def capture_image(filename: str, det: Detector = Depends(get_detector)):
    if not _CAPTURE_RE.fullmatch(filename):
        raise HTTPException(422, "Nom de fichier invalide.")
    path = os.path.join(det.logs_img_folder, filename)
    if not os.path.isfile(path):
        raise HTTPException(404, "Capture introuvable.")
    return FileResponse(path)
