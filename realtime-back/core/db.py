"""Stockage SQLite (stdlib) : historique des détections et réglages. Un fichier dans le dossier de données."""
import json
import os
import sqlite3
import threading

_DBS: dict[str, "Db"] = {}
_DBS_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY, date TEXT NOT NULL, heure TEXT NOT NULL, nom TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS logs_date ON logs(date);
CREATE INDEX IF NOT EXISTS logs_nom ON logs(nom COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
FIELDS = ("Date", "Heure", "Nom", "Details", "Image_Preuve")  # noms de colonnes attendus par le front


def get_db(data_dir: str) -> "Db":
    """Une seule connexion par dossier de données, partagée par tous les détecteurs."""
    key = os.path.abspath(data_dir)
    with _DBS_LOCK:
        if key not in _DBS:
            _DBS[key] = Db(data_dir)
        return _DBS[key]


class Db:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        # check_same_thread=False : tous les accès passent par self.lock
        self.conn = sqlite3.connect(os.path.join(data_dir, "detection.db"), check_same_thread=False, isolation_level=None)
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")  # WAL : un crash peut perdre la dernière écriture, jamais corrompre
        self.conn.executescript(SCHEMA)

    def execute(self, sql: str, params=()) -> list:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    # ── historique ──
    def add_log(self, date, heure, nom, details, image):
        self.execute("INSERT INTO logs(date, heure, nom, details, image) VALUES (?,?,?,?,?)", (date, heure, nom, details, image))

    def list_logs(self, limit: int, offset: int, q: str = "", date: str = "") -> dict:
        """q : texte cherché dans le nom ou le détail (nom de zone) ; date : AAAA-MM-JJ.
        shortcut: LIKE ne gère la casse que pour l'ASCII (« émilie » ne trouve pas « Émilie »)."""
        cond, args = [], []
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            cond.append("(nom LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\')")
            args += [like, like]
        if date:
            cond.append("date = ?")
            args.append(date)
        where = " WHERE " + " AND ".join(cond) if cond else ""
        rows = self.execute(f"SELECT date, heure, nom, details, image FROM logs{where} ORDER BY id DESC LIMIT ? OFFSET ?",
                            (*args, limit, offset))
        total = self.execute(f"SELECT COUNT(*) FROM logs{where}", tuple(args))[0][0]
        return {"total": total, "items": [dict(zip(FIELDS, r)) for r in rows]}

    def person_logs(self, name: str) -> list[tuple]:
        return self.execute("SELECT date, heure, nom, details, image FROM logs WHERE nom = ? COLLATE NOCASE ORDER BY id", (name,))

    def delete_person_logs(self, name: str):
        self.execute("DELETE FROM logs WHERE nom = ? COLLATE NOCASE", (name,))

    def purge_before(self, date: str):
        self.execute("DELETE FROM logs WHERE date < ?", (date,))

    # ── réglages (valeurs JSON) ──
    def all_settings(self) -> dict:
        return {k: json.loads(v) for k, v in self.execute("SELECT key, value FROM settings")}

    def save_settings(self, values: dict):
        with self.lock, self.conn:  # une transaction (un fsync) ; `with conn` annule tout si une erreur survient
            self.conn.execute("BEGIN")
            self.conn.executemany("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)",
                                  [(k, json.dumps(v)) for k, v in values.items()])
