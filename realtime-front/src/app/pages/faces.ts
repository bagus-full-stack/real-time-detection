import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DomSanitizer, SafeUrl } from '@angular/platform-browser';
import { Observable } from 'rxjs';
import { ApiService } from '../api.service';

@Component({
  selector: 'app-faces',
  imports: [FormsModule],
  template: `
    <h2>Galerie des visages</h2>
    @if (error()) { <p class="err">{{ error() }}</p> }
    <div class="grid">
      @for (n of names(); track n) {
        <div class="card">
          @if (imgs()[n]; as src) { <img [src]="src" [alt]="n" /> }
          <b>{{ n }}</b>
          <label class="watch" title="Envoie une alerte (webhook) à chaque arrivée">
            <input type="checkbox" [checked]="watch().includes(n.toLowerCase())" (change)="toggleWatch(n, $any($event.target).checked)" /> Alerte
          </label>
          <div>
            <button class="warn" (click)="rename(n)">Renommer</button>
            <button class="warn" (click)="exportData(n)" title="Photos, historique et captures (zip)">Exporter</button>
            <button class="danger" (click)="remove(n)" title="Efface aussi l'historique">X</button>
          </div>
        </div>
      } @empty { <p>Aucun visage enregistré.</p> }
    </div>

    @if (unknowns().length) {
      <h2>Inconnus récents</h2>
      <p class="hint">Visages non reconnus gardés au maximum 3 jours. Donne un nom pour les ajouter à la galerie.</p>
      <div class="grid">
        @for (u of unknowns(); track u) {
          <div class="card">
            @if (unkImgs()[u]; as src) { <img [src]="src" alt="Inconnu" /> }
            <input placeholder="Nom" [(ngModel)]="unkNames[u]" />
            <div>
              <button (click)="nameUnknown(u)" [disabled]="!unkNames[u]">Ajouter</button>
              <button class="danger" (click)="dropUnknown(u)">X</button>
            </div>
          </div>
        }
      </div>
    }
  `,
  styles: `
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 1.1rem; margin-bottom: 1.5rem; }
    .card { display: grid; gap: .6rem; text-align: center; transition: transform .2s, border-color .2s; }
    .card:hover { transform: translateY(-4px); border-color: var(--accent); }
    img { width: 100%; height: 170px; object-fit: cover; border-radius: 10px; }
    .card div { display: flex; gap: .4rem; justify-content: center; flex-wrap: wrap; }
    .watch { justify-content: center; color: var(--muted); font-size: .85rem; }
    .hint { color: var(--muted); margin-top: -.5rem; }
  `,
})
export class Faces implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private san = inject(DomSanitizer);
  names = signal<string[]>([]);
  watch = signal<string[]>([]);
  unknowns = signal<string[]>([]);
  imgs = signal<Record<string, SafeUrl>>({});
  unkImgs = signal<Record<string, SafeUrl>>({});
  unkNames: Record<string, string> = {};
  error = signal('');
  private urls: string[] = [];

  ngOnInit() { this.load(); }
  ngOnDestroy() { this.revoke(); }
  private revoke() { this.urls.forEach((u) => URL.revokeObjectURL(u)); this.urls = []; }

  /** Charge les images dans un signal ; les URLs sont gardées pour être libérées. */
  private fetchImages(items: string[], get: (n: string) => Observable<Blob>, target: typeof this.imgs) {
    target.set({});
    for (const n of items) {
      get(n).subscribe((b) => {
        const u = URL.createObjectURL(b);
        this.urls.push(u);
        target.update((m) => ({ ...m, [n]: this.san.bypassSecurityTrustUrl(u) }));
      });
    }
  }

  load() {
    this.api.faces().subscribe({
      next: (ns) => {
        this.revoke();
        this.names.set(ns);
        this.fetchImages(ns, (n) => this.api.faceImage(n), this.imgs);
      },
      error: () => this.error.set('API injoignable ou session expirée.'),
    });
    this.api.watchlist().subscribe((w) => this.watch.set(w));
    this.api.unknowns().subscribe((us) => {
      this.unknowns.set(us);
      this.fetchImages(us, (u) => this.api.unknownImage(u), this.unkImgs);
    });
  }

  private done = {
    next: () => { this.error.set(''); this.load(); },
    error: (e: { error?: { detail?: string } }) => this.error.set(e.error?.detail ?? 'Erreur.'),
  };
  toggleWatch(n: string, on: boolean) { this.api.setWatch(n, on).subscribe({ next: (w) => this.watch.set(w), error: this.done.error }); }
  nameUnknown(u: string) { this.api.nameUnknown(u, this.unkNames[u]).subscribe(this.done); }
  dropUnknown(u: string) { this.api.deleteUnknown(u).subscribe(this.done); }
  exportData(n: string) {
    this.api.exportFace(n).subscribe((b) => {
      const u = URL.createObjectURL(b);
      const a = document.createElement('a');
      a.href = u; a.download = `${n}.zip`; a.click();
      URL.revokeObjectURL(u);
    });
  }
  rename(n: string) {
    const to = prompt(`Nouveau nom pour ${n} :`, n);
    if (to && to !== n) this.api.rename(n, to).subscribe(this.done);
  }
  remove(n: string) {
    if (confirm('Supprimer ce visage ET tout son historique (logs, captures) ? Irréversible.')) this.api.remove(n).subscribe(this.done);
  }
}
