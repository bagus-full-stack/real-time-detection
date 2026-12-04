"""Galerie des visages connus : <nom>.jpg, puis <nom>__2.jpg, <nom>__3.jpg... pour plusieurs photos."""
import os

EXTS = (".jpg", ".jpeg", ".png")
SEP = "__"


def clean_name(name: str) -> str:
    """Nom de fichier sûr ; chaîne vide si rien d'exploitable. Jamais de '__' (réservé aux photos)."""
    s = "".join(c for c in name if c.isalnum() or c in (" ", "-", "_")).strip()
    while SEP in s:
        s = s.replace(SEP, "_")
    return s


def person_of(stem: str) -> str:
    return stem.split(SEP)[0]


def _stems(folder: str):
    return [(f, os.path.splitext(f)[0]) for f in os.listdir(folder) if f.lower().endswith(EXTS)]


def list_faces(folder: str) -> list[str]:
    return sorted({person_of(stem) for _, stem in _stems(folder)})


def face_files(folder: str, name: str) -> list[str]:
    """Toutes les photos d'une personne ; refuse tout nom non propre (anti path traversal)."""
    if not name or clean_name(name) != name:
        raise ValueError("Nom invalide")
    files = sorted(os.path.join(folder, f) for f, stem in _stems(folder) if person_of(stem) == name)
    if not files:
        raise FileNotFoundError(name)
    return files


def face_path(folder: str, name: str) -> str:
    return face_files(folder, name)[0]


def next_photo_path(folder: str, safe: str) -> str:
    """Première photo : <nom>.jpg ; ensuite <nom>__2.jpg, <nom>__3.jpg..."""
    taken = {stem for _, stem in _stems(folder)}
    stem, n = safe, 2
    while stem in taken:
        stem, n = f"{safe}{SEP}{n}", n + 1
    return os.path.join(folder, stem + ".jpg")


def rename_face(folder: str, old: str, new: str) -> str:
    files = face_files(folder, old)
    safe = clean_name(new)
    if not safe:
        raise ValueError("Nom invalide")
    try:
        face_files(folder, safe)
        raise FileExistsError(safe)
    except FileNotFoundError:
        pass
    for src in files:
        stem, ext = os.path.splitext(os.path.basename(src))
        os.rename(src, os.path.join(folder, safe + stem[len(old):] + ext))
    return safe


def delete_face(folder: str, name: str) -> None:
    for path in face_files(folder, name):
        os.remove(path)
