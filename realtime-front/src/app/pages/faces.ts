import { Component, OnInit, inject, signal } from '@angular/core';
import { DomSanitizer, SafeUrl } from '@angular/platform-browser';
import { ApiService } from '../api.service';

@Component({
  selector: 'app-faces',
  template: `
    <h2>Galerie des visages</h2>
    @if (error()) { <p class="err">{{ error() }}</p> }
    <div class="grid">
      @for (n of names(); track n) {
        <div class="card">
          @if (imgs()[n]; as src) { <img [src]="src" [alt]="n" /> }
          <b>{{ n }}</b>
          <div>
            <button class="warn" (click)="rename(n)">Renommer</button>
            <button class="danger" (click)="remove(n)">X</button>
          </div>
        </div>
      } @empty { <p>Aucun visage enregistré.</p> }
    </div>
  `,
  styles: `
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 1.1rem; }
    .card { display: grid; gap: .6rem; text-align: center; transition: transform .2s, border-color .2s; }
    .card:hover { transform: translateY(-4px); border-color: var(--accent); }
    img { width: 100%; height: 170px; object-fit: cover; border-radius: 10px; }
    .card div { display: flex; gap: .4rem; justify-content: center; }
  `,
})
export class Faces implements OnInit {
  private api = inject(ApiService);
  private san = inject(DomSanitizer);
  names = signal<string[]>([]);
  imgs = signal<Record<string, SafeUrl>>({});
  error = signal('');

  ngOnInit() { this.load(); }

  load() {
    this.api.faces().subscribe({
      next: (ns) => {
        this.names.set(ns);
        for (const n of ns) {
          this.api.faceImage(n).subscribe((b) =>
            this.imgs.update((m) => ({ ...m, [n]: this.san.bypassSecurityTrustUrl(URL.createObjectURL(b)) })));
        }
      },
      error: () => this.error.set('API injoignable ou clé invalide.'),
    });
  }

  private done = {
    next: () => { this.error.set(''); this.load(); },
    error: (e: { error?: { detail?: string } }) => this.error.set(e.error?.detail ?? 'Erreur.'),
  };
  rename(n: string) {
    const to = prompt(`Nouveau nom pour ${n} :`, n);
    if (to && to !== n) this.api.rename(n, to).subscribe(this.done);
  }
  remove(n: string) {
    if (confirm('Supprimer définitivement ce visage ?')) this.api.remove(n).subscribe(this.done);
  }
}
