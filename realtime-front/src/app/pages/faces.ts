import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DomSanitizer, SafeUrl } from '@angular/platform-browser';
import { Observable } from 'rxjs';
import { ApiService } from '../api.service';
import { DialogService } from '../dialog.service';

@Component({
  selector: 'app-faces',
  imports: [FormsModule],
  template: `
    <h1>Galerie des visages</h1>
    @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
    <div class="grid">
      @for (n of names(); track n) {
        <div class="card">
          @if (imgs()[n]; as src) { <img [src]="src" [alt]="n" /> }
          <b>{{ n }}</b>
          <label class="watch" title="Envoie une alerte (webhook) à chaque arrivée">
            <input type="checkbox" [checked]="watch().includes(n.toLowerCase())" (change)="toggleWatch(n, $any($event.target).checked)" /> Alerte
          </label>
          <div>
            <button class="warn" (click)="rename(n)" [attr.aria-label]="'Renommer ' + n">Renommer</button>
            <button class="warn" (click)="exportData(n)" [attr.aria-label]="'Exporter les données de ' + n" title="Photos, historique et captures (zip)">Exporter</button>
            <button class="danger" (click)="remove(n)" [attr.aria-label]="'Supprimer ' + n" title="Efface aussi l'historique">Supprimer</button>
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
            @if (unkImgs()[u]; as src) { <img [src]="src" alt="Visage inconnu" /> }
            <input placeholder="Nom" aria-label="Nom de cette personne" [(ngModel)]="unkNames[u]" />
            <div>
              <button class="warn" (click)="nameUnknown(u)" [disabled]="!unkNames[u]">Ajouter à la galerie</button>
              <button class="danger" (click)="dropUnknown(u)" aria-label="Supprimer ce visage inconnu">Supprimer</button>
            </div>
          </div>
        }
      </div>
    }
  `,
  styles: `
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 1.1rem; margin-bottom: 1.5rem; }
    .card { display: grid; gap: .6rem; text-align: center; transition: border-color .2s; }
    .card:hover { border-color: var(--accent); }
    img { width: 100%; height: 170px; object-fit: cover; border-radius: 10px; }
    .card div { display: flex; gap: .4rem; justify-content: center; flex-wrap: wrap; }
    .watch { justify-content: center; color: var(--muted); font-size: .85rem; }
    .hint { margin-top: -.5rem; }
  `,
})
export class Faces implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private san = inject(DomSanitizer);
  private dialog = inject(DialogService);
  names = signal<string[]>([]);
  watch = signal<string[]>([]);
  unknowns = signal<string[]>([]);
  imgs = signal<Record<string, SafeUrl>>({});
  unkImgs = signal<Record<string, SafeUrl>>({});
  unkNames: Record<string, string> = {};
  error = signal('');
  private urls = new Map<string, string>(); // "f:nom" / "u:fichier" -> URL blob à libérer

  ngOnInit() { this.load(); }
  ngOnDestroy() { this.urls.forEach((u) => URL.revokeObjectURL(u)); this.urls.clear(); }

  /** Ne télécharge que les images qu'on n'a pas déjà ; libère celles dont l'élément a disparu. */
  private fetchImages(items: string[], get: (n: string) => Observable<Blob>, target: typeof this.imgs, prefix: string) {
    const cur = target();
    const keep: Record<string, SafeUrl> = {};
    for (const n of items) if (cur[n]) keep[n] = cur[n];
    for (const n of Object.keys(cur)) {
      if (!items.includes(n)) { URL.revokeObjectURL(this.urls.get(prefix + n) ?? ''); this.urls.delete(prefix + n); }
    }
    target.set(keep);
    for (const n of items.filter((n) => !keep[n])) {
      get(n).subscribe((b) => {
        const u = URL.createObjectURL(b);
        this.urls.set(prefix + n, u);
        target.update((m) => ({ ...m, [n]: this.san.bypassSecurityTrustUrl(u) }));
      });
    }
  }

  load() {
    this.api.faces().subscribe({
      next: (ns) => {
        this.names.set(ns);
        this.fetchImages(ns, (n) => this.api.faceImage(n), this.imgs, 'f:');
      },
      error: () => this.error.set('API injoignable ou session expirée.'),
    });
    this.api.watchlist().subscribe((w) => this.watch.set(w));
    this.api.unknowns().subscribe((us) => {
      this.unknowns.set(us);
      this.fetchImages(us, (u) => this.api.unknownImage(u), this.unkImgs, 'u:');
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
  async rename(n: string) {
    const to = await this.dialog.ask(`Nouveau nom pour ${n} :`, n, 'Renommer');
    if (to && to !== n) this.api.rename(n, to).subscribe(this.done);
  }
  async remove(n: string) {
    const ok = await this.dialog.confirm(
      `Supprimer ${n} définitivement, avec son historique (logs et captures) ? Impossible à annuler.`, 'Supprimer définitivement', true);
    if (ok) this.api.remove(n).subscribe(this.done);
  }
}
