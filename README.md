# Détection temps réel

Application web de détection et de reconnaissance de personnes en direct.

- **Back** (`realtime-back/`) : API FastAPI. YOLO26 détecte et suit les personnes, DeepFace les reconnaît. Historique et réglages dans SQLite.
- **Front** (`realtime-front/`) : Angular, installable comme application (PWA). Pages Direct, Galerie, Logs, Stats.
- Deux sources vidéo : la **caméra du navigateur** (les images partent vers l'API) ou des **caméras IP** (RTSP/HTTP) lues par le serveur.

```
navigateur ──► nginx (web, port 80) ──► /api ──► FastAPI (api, interne) ──► volume /data
```

L'API n'est jamais exposée directement : nginx la joint en interne sous `/api`.

## Démarrage local

Prérequis : Docker.

```bash
cp .env.example .env          # puis remplacer API_KEY
python -c "import secrets; print(secrets.token_hex(32))"   # génère une clé
docker compose up -d --build
```

Ouvrir http://localhost:8080 et saisir la clé API. L'API écoute aussi sur `127.0.0.1:8000` (fichier `docker-compose.override.yml`, local uniquement).

Développement du front avec rechargement à chaud :

```bash
cd realtime-front && npm ci && npm start     # http://localhost:4200, proxy /api vers localhost:8000
```

La caméra du navigateur exige HTTPS ou `localhost`.

## Configuration

Variables d'environnement (`.env` en local, interface Coolify en production) :

| Variable | Défaut | Rôle |
|---|---|---|
| `API_KEY` | — | Clé exigée dans l'en-tête `X-API-Key`. En production, l'API refuse de démarrer sans elle. |
| `APP_ENV` | `production` | `dev` tolère une config ouverte (clé absente) avec un avertissement. |
| `ALLOWED_ORIGIN` | `http://localhost:8080` | Origines CORS, séparées par des virgules. `*` est refusé en production. |
| `TZ` | `Europe/Paris` | Fuseau des heures de logs, de stats et de la rétention. |
| `RETENTION_DAYS` | `30` | Durée de conservation des logs et captures (réglable ensuite dans l'interface). |
| `MAX_ACTIVE_SESSIONS` | `3` | Sessions simultanées maximum (un modèle YOLO en mémoire par caméra active). |
| `CAMERAS` | vide | Caméras IP : `entree=rtsp://user:mdp@192.168.1.20/stream,garage=http://…` |
| `ALERT_WEBHOOK_URL` | vide | Webhook (Slack, Discord, n8n) appelé pour un inconnu, une entrée de zone ou une personne surveillée. |
| `ALERT_ON_KNOWN` | `0` | `1` : alerter aussi pour toutes les personnes connues. |
| `FACE_DISTANCE_THRESHOLD` | `0.30` | Seuil de reconnaissance (plus bas = plus strict). Réglable dans l'interface. |
| `MIN_SHARPNESS` | `40` | Netteté minimale d'une photo de visage enregistrée. |

## Plusieurs caméras

Définir `CAMERAS` : chaque nom apparaît dans la liste « Source » de la page Direct. Chaque caméra a son propre détecteur (suivi, zone) ; la galerie, les logs et les réglages sont communs. Les URL ne sont jamais renvoyées au navigateur (elles peuvent contenir un mot de passe).

- Une seule session par caméra, et au plus `MAX_ACTIVE_SESSIONS` en parallèle.
- Les caméras doivent être joignables **depuis le serveur** : un VPS ne voit pas ton réseau local sans VPN.
- Un flux perdu est retenté toutes les 5 s.
- Une seule webcam de navigateur à la fois.
- Chaque flux est analysé à environ 5 images par seconde : prévoir de la marge de calcul sur un VPS sans GPU.

## Fonctions

- Détection et suivi (YOLO26 nano, variante pose disponible), reconnaissance par vote sur plusieurs images, anti-usurpation optionnelle.
- Galerie : plusieurs photos par personne, contrôle de qualité à l'enregistrement, inconnus récents à nommer (opt-in, 3 jours).
- **Zones nommées** (jusqu'à 5 par caméra, rectangles) : chaque entrée est journalisée avec le nom de la zone et déclenche l'alerte webhook.
- **Lignes de passage** (jusqu'à 3 par caméra) : chaque traversée est comptée en entrée ou en sortie, journalisée sans alerte, et totalisée par jour dans Stats. Une flèche sur l'image montre le sens « entrée » ; le bouton « Inverser » le change. Une même personne ne compte qu'une traversée par ligne toutes les 2 s.
- Zones et lignes se tracent sur l'image ou se choisissent dans une liste de formes prédéfinies (accessible au clavier). Elles sont gardées par caméra dans la base et survivent à un redémarrage ; les compteurs repartent de zéro.
- Page **Caméras** : mosaïque de toutes les caméras IP configurées, avec « Tout démarrer » et « Tout arrêter » ; un clic ouvre la caméra dans Direct.
- Liste de surveillance avec alerte webhook.
- Historique paginé avec captures et filtre par nom, zone ou date ; statistiques (par heure, par jour, par personne, passages) ; présence par jour avec export CSV.
- Capture floutée sur option.

## Données personnelles (RGPD)

Les visages sont des données biométriques.

- Le démarrage d'une session exige la case de consentement ; le serveur le journalise avec l'IP.
- Rétention automatique des logs et captures (`RETENTION_DAYS`).
- Export de toutes les données d'une personne (zip) et effacement complet (photos, historique, captures) depuis la Galerie.
- Le volume `/data` contient `faces/`, les captures, la base `detection.db` et les poids des modèles : à protéger et à sauvegarder. Rien de cela n'est versionné.

## API

Toutes les routes, sauf `GET /health`, exigent `X-API-Key`. Le paramètre `?cam=<nom>` choisit la caméra IP (vide : caméra du navigateur).

| Route | Rôle |
|---|---|
| `POST /camera/start` `POST /camera/stop` | Démarre (avec `{"consent": true}`) ou arrête la session |
| `POST /frame` | Image JPEG du navigateur, renvoie l'image annotée |
| `GET /camera/frame` | Dernière image annotée d'une caméra IP |
| `GET /status` `PUT /settings` `PUT /areas` `PUT /retention` | État et réglages ; `/areas` remplace les zones et lignes de la caméra |
| `GET /faces` `POST /faces/capture` `PATCH/DELETE /faces/{nom}` `GET /faces/{nom}/export` | Galerie et RGPD |
| `GET /unknowns` `POST /unknowns/{fichier}/name` `DELETE /unknowns/{fichier}` | Inconnus récents |
| `GET /watchlist` `PUT /faces/{nom}/watch` | Liste de surveillance |
| `GET /logs?q=&date=` `GET /logs/captures/{fichier}` `GET /stats` `GET /presence` | Historique et statistiques |

La documentation interactive est sur `/docs` quand l'API est joignable directement.

## Tests

```bash
cd realtime-back && pip install -r requirements-dev.txt && python -m pytest -q    # sans les bibliothèques lourdes, elles sont simulées
cd realtime-front && npm ci && npx ng test --watch=false
```

Pour exécuter les tests du back avec les vraies bibliothèques, utiliser l'image Docker :

```bash
docker compose build api
docker run --rm -u root -e APP_ENV=dev -v "$PWD/realtime-back:/app" -w /app realtimedetection-api \
  sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q"
```

## Déploiement (Coolify, VPS sans GPU)

1. Créer une ressource de type **Docker Compose** pointant sur ce dépôt.
2. Définir les variables `API_KEY` et `ALLOWED_ORIGIN` (l'URL publique), et si besoin les autres.
3. Assigner le domaine au service `web` (port 80). Le service `api` n'est jamais exposé.
4. Le HTTPS est géré par Coolify (nécessaire à la caméra du navigateur) ; ajouter HSTS à ce niveau.

L'image `api` installe PyTorch en version **CPU** pour éviter ~3 Go de bibliothèques CUDA. Le premier démarrage télécharge les poids YOLO et DeepFace dans le volume `/data`.

### CI/CD

`.github/workflows/ci.yml` (push sur `master` et pull requests) : tests du back, tests et build du front, construction des images Docker avec les tests du back dans l'image. Sur `master`, le job `deploy` appelle le webhook Coolify si les secrets GitHub `COOLIFY_WEBHOOK` et `COOLIFY_TOKEN` sont définis ; sinon il passe sans déployer.

## Sécurité

- Clé API comparée en temps constant ; limitation de débit (`slowapi`).
- nginx envoie une CSP stricte, `nosniff`, `Referrer-Policy` et `Permissions-Policy`. La clé API du navigateur est gardée en `sessionStorage` (effacée à la fermeture de l'onglet).
- Les URL de caméras ne viennent que de l'administrateur (`CAMERAS`), jamais d'un utilisateur : pas de requête vers un hôte interne arbitraire.
- Les noms de fichiers sont nettoyés contre le path traversal.
