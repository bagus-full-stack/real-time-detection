"""Statistiques de fréquentation, calculées en SQL sur l'historique."""
ZONE_EVENT = "Zone (entrée)"
SPOOF_EVENT = "Usurpation suspectée"  # photo/écran présenté devant la caméra (anti-spoofing DeepFace)
LINE_IN, LINE_OUT = "Passage (entrée)", "Passage (sortie)"  # traversée d'une ligne de comptage
NOT_PEOPLE = ("Inconnu", ZONE_EVENT, SPOOF_EVENT, LINE_IN, LINE_OUT)  # évènements qui ne sont pas des personnes (présence, stats)


def compute(db) -> dict:
    by_hour = [0] * 24
    for hour, n in db.execute("SELECT CAST(substr(heure, 1, 2) AS INTEGER), COUNT(*) FROM logs GROUP BY 1"):
        if 0 <= hour < 24:
            by_hour[hour] = n
    days = db.execute("SELECT date, COUNT(*) FROM logs GROUP BY date ORDER BY date DESC LIMIT 30")
    names = db.execute("SELECT nom, COUNT(*) AS n FROM logs GROUP BY nom ORDER BY n DESC LIMIT 10")
    passes = {}
    for date, nom, n in db.execute("SELECT date, nom, COUNT(*) FROM logs WHERE nom IN (?, ?) GROUP BY date, nom "
                                   "ORDER BY date DESC LIMIT 60", (LINE_IN, LINE_OUT)):
        passes.setdefault(date, {"date": date, "entrees": 0, "sorties": 0})["entrees" if nom == LINE_IN else "sorties"] = n
    return {"by_hour": by_hour, "by_day": dict(sorted(days)), "by_name": dict(names), "total": sum(by_hour),
            "passages": list(passes.values())}


def presence(db, max_rows: int = 500) -> list[dict]:
    """Première et dernière détection de chaque personne, par jour. Un log est écrit toutes les ~30 s tant que
    la personne reste visible : l'intervalle est donc précis à une demi-minute près."""
    marks = ",".join("?" * len(NOT_PEOPLE))
    rows = db.execute(f"SELECT date, nom, MIN(heure), MAX(heure) FROM logs WHERE nom NOT IN ({marks}) "
                      "GROUP BY date, nom ORDER BY date DESC, nom LIMIT ?", (*NOT_PEOPLE, max_rows))
    return [{"date": d, "nom": n, "arrivee": a, "depart": b} for d, n, a, b in rows]
