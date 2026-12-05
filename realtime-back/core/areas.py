"""Zones nommées (rectangles) et lignes de passage d'une caméra. Coordonnées en fractions 0..1 de l'image."""
MAX_ZONES, MAX_LINES = 5, 3
MIN_LINE = 0.02  # longueur minimale d'une ligne (fraction de l'image)


def _point(p) -> tuple[float, float]:
    if len(p) != 2 or not all(0 <= v <= 1 for v in p):
        raise ValueError("Point invalide : [x, y] entre 0 et 1.")
    return float(p[0]), float(p[1])


def clean_areas(zones: list[dict], lines: list[dict]) -> tuple[list[dict], list[dict]]:
    """Valide et normalise ; ValueError avec un message lisible. Les noms sont uniques par type, sans tenir compte de la casse."""
    if len(zones) > MAX_ZONES or len(lines) > MAX_LINES:
        raise ValueError(f"Au plus {MAX_ZONES} zones et {MAX_LINES} lignes par caméra.")
    out_z, out_l = [], []
    for z in zones:
        r = list(z["rect"])
        if len(r) != 4 or not all(0 <= v <= 1 for v in r) or not (r[0] < r[2] and r[1] < r[3]):
            raise ValueError("Zone invalide : [x1, y1, x2, y2] entre 0 et 1, avec x1<x2 et y1<y2.")
        out_z.append({"name": z["name"].strip(), "rect": [float(v) for v in r]})
    for ln in lines:
        a, b = _point(ln["a"]), _point(ln["b"])
        if ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 < MIN_LINE:
            raise ValueError("Ligne trop courte.")
        out_l.append({"name": ln["name"].strip(), "a": list(a), "b": list(b)})
    for kind, items in (("zone", out_z), ("ligne", out_l)):
        names = [i["name"].lower() for i in items]
        if "" in names or len(set(names)) != len(names):
            raise ValueError(f"Nom de {kind} vide ou déjà utilisé.")
    return out_z, out_l


def inside(rect, p) -> bool:
    return rect[0] <= p[0] <= rect[2] and rect[1] <= p[1] <= rect[3]


def side(a, b, p) -> float:
    """> 0 d'un côté de la droite a->b, < 0 de l'autre."""
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def crossed(a, b, prev, cur) -> int:
    """+1 si le déplacement prev->cur traverse le segment a-b du côté négatif au côté positif (« entrée »), -1 en sens inverse, 0 sinon."""
    d1, d2 = side(a, b, prev), side(a, b, cur)
    if d1 * d2 >= 0:
        return 0
    if side(prev, cur, a) * side(prev, cur, b) >= 0:  # la trajectoire passe à côté du segment
        return 0
    return 1 if d1 < 0 else -1
