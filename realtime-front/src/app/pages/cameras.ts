import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ApiService } from '../api.service';

interface Tile { name: string; running: boolean; message: string; url: string; busy: boolean }

/** Mosaïque des caméras IP : une vignette par caméra configurée côté serveur (CAMERAS). */
@Component({
  selector: 'app-cameras',
  imports: [FormsModule],
  template: `
    <h1>Caméras</h1>
    @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
    @if (!tiles().length) {
      <p>Aucune caméra IP configurée. Définis la variable <code>CAMERAS</code> sur le serveur (voir le README).</p>
    } @else {
      <div class="bar">
        <label>
          <input type="checkbox" [(ngModel)]="consent" />
          Les personnes filmées sont informées et ont consenti.
        </label>
        <button (click)="startAll()" [disabled]="!consent">Tout démarrer</button>
        <button class="warn" (click)="stopAll()">Tout arrêter</button>
      </div>
      <div class="grid">
        @for (t of tiles(); track t.name) {
          <article class="card tile">
            <button class="open" (click)="open(t.name)" [attr.aria-label]="'Ouvrir ' + t.name + ' dans Direct'">
              @if (t.url) { <img [src]="t.url" [alt]="'Flux de ' + t.name" /> }
              @else { <span>{{ t.running ? 'En attente d’une image…' : 'Arrêtée' }}</span> }
            </button>
            <div class="meta">
              <b>{{ t.name }}</b>
              <span class="pill" [class.on]="t.running">{{ t.running ? 'EN DIRECT' : 'ARRÊTÉE' }}</span>
            </div>
            @if (t.message.startsWith('❌')) { <small class="err">{{ t.message }}</small> }
          </article>
        }
      </div>
    }
  `,
  styles: `
    .bar { display: flex; flex-wrap: wrap; gap: .75rem 1rem; align-items: center; margin-bottom: 1.25rem; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 1.1rem; }
    .tile { display: grid; gap: .6rem; padding: .5rem; }
    .open { padding: 0; min-height: 0; aspect-ratio: 4 / 3; display: grid; place-items: center; background: #000; color: var(--muted); border-radius: 10px; overflow: hidden; }
    img { width: 100%; height: 100%; object-fit: contain; display: block; }
    .meta { display: flex; justify-content: space-between; align-items: center; padding: 0 .4rem .3rem; }
    .pill { font-size: .7rem; font-weight: 700; letter-spacing: .08em; color: var(--muted); }
    .pill.on { color: var(--ok); }
  `,
})
export class Cameras implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private router = inject(Router);
  tiles = signal<Tile[]>([]);
  error = signal('');
  consent = false;
  private timer?: ReturnType<typeof setInterval>;
  private n = 0;

  ngOnInit() {
    this.api.cameras().subscribe((names) =>
      this.tiles.set(names.map((name) => ({ name, running: false, message: '', url: '', busy: false }))));
    this.timer = setInterval(() => this.tick(), 500);
  }
  ngOnDestroy() {
    clearInterval(this.timer);
    this.tiles().forEach((t) => URL.revokeObjectURL(t.url));
  }

  /** Toutes les 2 s l'état de chaque caméra ; toutes les 0,5 s l'image de celles qui tournent. Une requête à la fois par vignette. */
  tick() {
    if (document.hidden) return;
    this.n++;
    for (const t of this.tiles()) {
      if (t.busy) continue;
      if (this.n % 4 === 1) {
        t.busy = true;
        this.api.status(t.name).subscribe({
          next: (s) => {
            t.running = s.running; t.message = s.message; t.busy = false;
            if (!s.running) this.setUrl(t, '');
            this.bump();
          },
          error: () => { t.busy = false; },
        });
      } else if (t.running) {
        t.busy = true;
        this.api.cameraFrame(t.name).subscribe({
          next: (img) => { if (img.size) this.setUrl(t, URL.createObjectURL(img)); t.busy = false; this.bump(); },
          error: () => { t.busy = false; },
        });
      }
    }
  }
  private setUrl(t: Tile, url: string) { if (t.url) URL.revokeObjectURL(t.url); t.url = url; }
  private bump() { this.tiles.update((a) => [...a]); }

  startAll() {
    this.error.set('');
    for (const t of this.tiles().filter((t) => !t.running)) {
      this.api.start(this.consent, t.name).subscribe({
        next: (s) => { t.running = s.running; t.message = s.message; this.bump(); },
        error: (e) => this.error.set(`${t.name} : ${e.error?.detail ?? 'démarrage impossible.'}`),
      });
    }
  }
  stopAll() {
    for (const t of this.tiles().filter((t) => t.running)) this.api.stop(t.name).subscribe(() => { t.running = false; this.setUrl(t, ''); this.bump(); });
  }
  open(name: string) { this.api.cam.set(name); this.router.navigateByUrl('/'); }
}
