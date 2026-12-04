# api/deps.py — configuration, auth par clé API et rate limiting (même schéma que FasoConnect)
import logging
import os
import secrets

from fastapi import HTTPException, Request, Security
from fastapi.security.api_key import APIKeyHeader
from slowapi import Limiter
from slowapi.util import get_remote_address

logger = logging.getLogger(__name__)

APP_ENV = os.getenv("APP_ENV", "production").lower()
IS_DEV = APP_ENV in ("dev", "development", "test")
API_KEY = os.getenv("API_KEY")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGIN", "http://localhost:4200").split(",") if o.strip()]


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
        raise RuntimeError(msg + ". Définis-les dans .env ou mets APP_ENV=dev.")


def _check(key: str | None) -> bool:
    if not API_KEY:  # uniquement possible en dev (voir check_config)
        return True
    if not secrets.compare_digest((key or "").encode(), API_KEY.encode()):
        raise HTTPException(403, "Clé API invalide ou manquante. Ajoute le header X-API-Key.")
    return True


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def verify_api_key(key: str = Security(api_key_header)):
    return _check(key)


async def verify_stream_key(request: Request, key: str = Security(api_key_header)):
    """/stream seulement : une balise <img> ne peut pas envoyer de header, on accepte ?key=."""
    return _check(key or request.query_params.get("key"))


limiter = Limiter(key_func=get_remote_address, default_limits=["300/minute"])
