# api/main.py
import logging
import os
import re
import threading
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

from api.deps import ALLOWED_ORIGINS, CAMERAS, MAX_ACTIVE, check_config, limiter, verify_api_key
from core import faces, stats
from core.areas import MAX_LINES, MAX_ZONES
from core.detector import FACE_MODELS, MODELS, Detector

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = os.getenv("DATA_DIR", "./data")

_detectors: dict[str, Detector] = {}  # caméra -> détecteur ; "" = caméra du navigateur. Données (galerie, logs) partagées.
_registry_lock = threading.Lock()
_start_lock = threading.Lock()


def get_detector(cam: str = Query("", max_length=50)) -> Detector:
    """Un détecteur par caméra (le suivi ne doit pas se mélanger) ; tous partagent DATA_DIR."""
    if cam and cam not in CAMERAS:
        raise HTTPException(404, "Caméra inconnue.")
    with _registry_lock:
        if cam not in _detectors:
            _detectors[cam] = Detector(DATA_DIR, cam)
        return _detectors[cam]


def _all_detectors() -> list[Detector]:
    with _registry_lock:  # une requête vers une nouvelle caméra peut modifier le dict pendant qu'on le parcourt
        return list(_detectors.values())


def sync_shared(det: Detector):
    """Réglages et liste de surveillance sont communs : les autres détecteurs les relisent."""
    for d in _all_detectors():
        if d is not det:
            d.reload_shared()


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_config()
    yield
    for det in _all_detectors():
        det.stop()


app = FastAPI(title="Real-time detection API", version="1.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["*"], allow_headers=["*"])

auth = [Depends(verify_api_key)]


# ── Modèles ───────────────────────────────────────────────────────────

class StartRequest(BaseModel):
    consent: bool  # les personnes filmées sont informées et ont consenti


class ZoneItem(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    rect: list[float] = Field(min_length=4, max_length=4)  # [x1, y1, x2, y2] en fractions de l'image


class LineItem(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    a: list[float] = Field(min_length=2, max_length=2)  # [x, y] ; le sens « entrée » est à gauche de a -> b
    b: list[float] = Field(min_length=2, max_length=2)


class AreasBody(BaseModel):
    zones: list[ZoneItem] = Field(default_factory=list, max_length=5)
    lines: list[LineItem] = Field(default_factory=list, max_length=3)


class RetentionBody(BaseModel):
    days: int = Field(ge=1, le=365)


class SettingsUpdate(BaseModel):
    tracking: Optional[bool] = None
    face_rec: Optional[bool] = None
    model: Optional[Literal[MODELS]] = None
    blur_captures: Optional[bool] = None
    face_model: Optional[Literal[FACE_MODELS]] = None
    face_threshold: Optional[float] = Field(None, ge=0.05, le=0.9)  # distance cosinus max pour reconnaître
    anti_spoofing: Optional[bool] = None
    keep_unknowns: Optional[bool] = None


class WatchBody(BaseModel):
    watch: bool


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=50)


# ── Système ───────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/cameras", dependencies=auth)
def cameras():
    return list(CAMERAS)  # noms seulement : les URLs peuvent contenir des mots de passe


@app.get("/status", dependencies=auth)
def status(det: Detector = Depends(get_detector)):
    return {**det.status(), "retention_days": det.retention_days, "models": list(MODELS),
            "max_zones": MAX_ZONES, "max_lines": MAX_LINES}


@app.post("/camera/start", dependencies=auth)
def start(request: Request, body: StartRequest, det: Detector = Depends(get_detector),
          cam: str = Query("", max_length=50)):
    if not body.consent:
        raise HTTPException(400, "Consentement des personnes filmées requis.")
    with _start_lock:  # vérifier puis démarrer d'un bloc : « Tout démarrer » envoie N requêtes à la fois
        if det.running:  # un seul détecteur partagé : pas de 2e session en parallèle
            raise HTTPException(409, "Une session est déjà active. Arrêtez-la d'abord.")
        if sum(d.running for d in _all_detectors()) >= MAX_ACTIVE:
            raise HTTPException(503, "Trop de sessions actives sur ce serveur. Réessayez plus tard.")
        logger.info("Consentement déclaré, session démarrée depuis %s", request.client.host if request.client else "?")
        det.start(CAMERAS.get(cam))
    return det.status()


@app.post("/camera/stop", dependencies=auth)
def stop(det: Detector = Depends(get_detector)):
    det.stop()
    return det.status()


@app.put("/settings", dependencies=auth)
def update_settings(body: SettingsUpdate, det: Detector = Depends(get_detector)):
    det.update_settings(**body.model_dump())
    sync_shared(det)
    return det.status()


MAX_FRAME_BYTES = 2_000_000


@app.post("/frame", dependencies=auth)
@limiter.limit("1200/minute")
async def frame(request: Request, det: Detector = Depends(get_detector)):
    """Image JPEG du navigateur -> même image annotée."""
    if not det.running:
        raise HTTPException(409, "Caméra arrêtée.")
    if int(request.headers.get("content-length") or 0) > MAX_FRAME_BYTES:
        raise HTTPException(413, "Image trop volumineuse.")
    data = await request.body()
    if len(data) > MAX_FRAME_BYTES:
        raise HTTPException(413, "Image trop volumineuse.")
    try:
        out = await run_in_threadpool(det.process_frame, data)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return Response(out, media_type="image/jpeg")


@app.get("/camera/frame", dependencies=auth)
@limiter.limit("1200/minute")
def camera_frame(request: Request, det: Detector = Depends(get_detector)):
    """Dernière image annotée d'une caméra IP (le navigateur l'interroge)."""
    if not det.running:
        raise HTTPException(409, "Caméra arrêtée.")
    if det.latest_jpeg is None:
        return Response(status_code=204)
    return Response(det.latest_jpeg, media_type="image/jpeg")


@app.put("/areas", dependencies=auth)
def set_areas(body: AreasBody, det: Detector = Depends(get_detector)):
    """Zones nommées et lignes de passage de cette caméra (remplace tout)."""
    try:
        det.set_areas([z.model_dump() for z in body.zones], [ln.model_dump() for ln in body.lines])
    except ValueError as e:
        raise HTTPException(422, str(e))
    return det.status()


@app.put("/retention", dependencies=auth)
def set_retention(body: RetentionBody, det: Detector = Depends(get_detector)):
    det.set_retention(body.days)
    sync_shared(det)
    return {"retention_days": det.retention_days}


@app.get("/presence", dependencies=auth)
def get_presence(det: Detector = Depends(get_detector)):
    return stats.presence(det.db)


@app.get("/stats", dependencies=auth)
def get_stats(det: Detector = Depends(get_detector)):
    return stats.compute(det.db)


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
    new = _face_errors(det.rename_person, name, body.name)
    sync_shared(det)
    return {"name": new}


@app.get("/watchlist", dependencies=auth)
def watchlist(det: Detector = Depends(get_detector)):
    return sorted(det.watchlist)


@app.put("/faces/{name}/watch", dependencies=auth)
def watch_face(name: str, body: WatchBody, det: Detector = Depends(get_detector)):
    """Alerte (webhook) à chaque arrivée de cette personne."""
    _face_errors(det.set_watch, name, body.watch)
    sync_shared(det)
    return sorted(det.watchlist)


@app.get("/unknowns", dependencies=auth)
def list_unknowns(det: Detector = Depends(get_detector)):
    return det.list_unknowns()


@app.get("/unknowns/{filename}/image", dependencies=auth)
def unknown_image(filename: str, det: Detector = Depends(get_detector)):
    return FileResponse(_face_errors(det.unknown_path, filename))


@app.post("/unknowns/{filename}/name", dependencies=auth, status_code=204)
def name_unknown(filename: str, body: NameBody, det: Detector = Depends(get_detector)):
    _face_errors(det.name_unknown, filename, body.name)


@app.delete("/unknowns/{filename}", dependencies=auth, status_code=204)
def delete_unknown(filename: str, det: Detector = Depends(get_detector)):
    _face_errors(det.delete_unknown, filename)


@app.get("/faces/{name}/export", dependencies=auth)
def export_face(name: str, det: Detector = Depends(get_detector)):
    """Toutes les données d'une personne (photos, historique, captures) dans un zip."""
    data = _face_errors(det.export_person, name)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


@app.delete("/faces/{name}", dependencies=auth, status_code=204)
def delete_face(name: str, det: Detector = Depends(get_detector)):
    """Droit à l'effacement : photos + historique + captures de la personne."""
    _face_errors(det.erase_person, name)
    sync_shared(det)


# ── Historique ────────────────────────────────────────────────────────

_CAPTURE_RE = re.compile(r"\d{8}_\d{6}_[\w \-]+\.jpg")


@app.get("/logs", dependencies=auth)
def list_logs(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
              q: str = Query("", max_length=50), date: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
              det: Detector = Depends(get_detector)):
    return det.db.list_logs(limit, offset, q.strip(), date)  # plus récent d'abord


@app.get("/logs/captures/{filename}", dependencies=auth)
def capture_image(filename: str, det: Detector = Depends(get_detector)):
    if not _CAPTURE_RE.fullmatch(filename):
        raise HTTPException(422, "Nom de fichier invalide.")
    path = os.path.join(det.logs_img_folder, filename)
    if not os.path.isfile(path):
        raise HTTPException(404, "Capture introuvable.")
    return FileResponse(path)
