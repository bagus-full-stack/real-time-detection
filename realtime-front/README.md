# Front (Angular)

Interface de l'application : voir le [README du projet](../README.md).

```bash
npm ci
npm start                  # http://localhost:4200, proxy /api vers http://localhost:8000
npx ng test --watch=false  # tests Vitest
npm run build              # production, dans dist/realtime-front/browser
```

- Pages : Direct (`pages/live.ts`), Galerie, Logs, Stats. Appels à l'API dans `api.service.ts`.
- Le build de production n'inline pas de script (la CSP de `nginx.conf` l'interdit).
- Le service worker `public/sw.js` n'est enregistré qu'en production.
