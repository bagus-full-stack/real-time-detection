"""Galerie des visages connus : fichiers <nom>.jpg dans un dossier."""
import os

EXTS = (".jpg", ".jpeg", ".png")


def clean_name(name: str) -> str:
    """Nom de fichier sûr ; chaîne vide si rien d'exploitable."""
    return "".join(c for c in name if c.isalnum() or c in (" ", "-", "_")).strip()


def list_faces(folder: str) -> list[str]:
    return sorted(os.path.splitext(f)[0] for f in os.listdir(folder) if f.lower().endswith(EXTS))


def face_path(folder: str, name: str) -> str:
    """Chemin du visage ; refuse tout nom qui n'est pas déjà propre (anti path traversal)."""
    if not name or clean_name(name) != name:
        raise ValueError("Nom invalide")
    for ext in EXTS:
        path = os.path.join(folder, name + ext)
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(name)


def rename_face(folder: str, old: str, new: str) -> str:
    src = face_path(folder, old)
    safe = clean_name(new)
    if not safe:
        raise ValueError("Nom invalide")
    dst = os.path.join(folder, safe + os.path.splitext(src)[1])
    if os.path.exists(dst):
        raise FileExistsError(safe)
    os.rename(src, dst)
    return safe


def delete_face(folder: str, name: str) -> None:
    os.remove(face_path(folder, name))
