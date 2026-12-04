# api/deps.py — configuration, comptes (USERS), jetons signés et rate limiting
import logging
import os
import secrets

from fastapi import HTTPException, Security
from fastapi.security.api_key import APIKeyHeader
from slowapi import Limiter
from slowapi.util import get_remote_address

from core.faces import clean_name

logger = logging.getLogger(__name__)

APP_ENV = os.getenv("APP_ENV", "production").lower()
IS_DEV = APP_ENV in ("dev", "development", "test")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGIN", "http://localhost:4200").split(",") if o.strip()]
API_KEY = os.getenv("API_KEY")
MAX_ACTIVE = int(os.getenv("MAX_ACTIVE_SESSIONS", "3"))  # chaque session charge un modèle YOLO en mémoire


def _parse_cameras(raw: str) -> dict[str, str]:
    """CAMERAS="entree=rtsp://user:pw@10.0.0.5/stream,garage=http://..." : définies par l'admin seulement,
    jamais par un utilisateur (sinon le serveur pourrait être poussé à joindre n'importe quel hôte interne)."""
    cams = {}
    for item in filter(None, (i.strip() for i in raw.split(","))):
        name, _, url = item.partition("=")
        if url and clean_name(name) == name:
            cams[name] = url
    return cams


CAMERAS = _parse_cameras(os.getenv("CAMERAS", ""))


def check_config() -> None:
    """Refuse de démarrer en production avec une config ouverte."""
    problems = []
    if not API_KEY:
        problems.append("API_KEY manquante")
    if "*" in ALLOWED_ORIGINS:
        problems.append("ALLOWED_ORIGIN='*' interdit")
    if not problems:
        return
    msg = "Configuration non sécurisée : " + ", ".join(problems)
    if IS_DEV:
        logger.warning(msg + " (toléré car APP_ENV=%s)", APP_ENV)
    else:
        raise RuntimeError(msg + ". Définis-les dans les variables d'environnement ou mets APP_ENV=dev.")


def _check(key: str | None) -> bool:
    if not API_KEY:  # uniquement possible en dev (voir check_config)
        return True
    if not secrets.compare_digest((key or "").encode(), API_KEY.encode()):
        raise HTTPException(403, "Clé API invalide ou manquante. Ajoute le header X-API-Key.")
    return True


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def verify_api_key(key: str = Security(api_key_header)):
    return _check(key)


limiter = Limiter(key_func=get_remote_address, default_limits=["300/minute"])
