import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiService, LogRow } from '../api.service';

const PAGE = 25;

@Component({
  selector: 'app-logs',
  template: `
    <h1>Historique ({{ total() }})</h1>
    @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
    <div class="card scroll">
      <table>
        <thead><tr><th>Date</th><th>Heure</th><th>Nom</th><th>Détails</th><th>Capture</th></tr></thead>
        <tbody>
          @for (r of rows(); track $index) {
            <tr>
              <td>{{ r.Date }}</td><td>{{ r.Heure }}</td><td>{{ r.Nom }}</td><td>{{ r.Details }}</td>
              <td><button class="warn" (click)="open(r.Image_Preuve)" [attr.aria-label]="'Ouvrir la capture de ' + r.Nom + ' à ' + r.Heure">Ouvrir</button></td>
            </tr>
          } @empty { <tr><td colspan="5">Aucune détection pour le moment.</td></tr> }
        </tbody>
      </table>
    </div>
    <p class="pager">
      <button class="warn" (click)="go(-PAGE)" [disabled]="offset() === 0">Précédent</button>
      <span class="hint">Page {{ offset() / PAGE + 1 }} sur {{ pages() }}</span>
      <button class="warn" (click)="go(PAGE)" [disabled]="offset() + PAGE >= total()">Suivant</button>
    </p>
  `,
  styles: `
    .scroll { overflow-x: auto; padding: .5rem 1.1rem; }
    table { width: 100%; border-collapse: collapse; min-width: 560px; }
    th { color: var(--muted); font-size: .75rem; text-transform: uppercase; letter-spacing: .06em; }
    td, th { padding: .5rem; text-align: left; border-bottom: 1px solid var(--border); }
    tbody tr:hover { background: rgb(255 255 255 / .04); }
    .pager { display: flex; gap: .75rem; align-items: center; }
  `,
})
export class Logs implements OnInit {
  private api = inject(ApiService);
  readonly PAGE = PAGE;
  rows = signal<LogRow[]>([]);
  total = signal(0);
  offset = signal(0);
  error = signal('');
  pages = () => Math.max(1, Math.ceil(this.total() / PAGE));

  ngOnInit() { this.load(); }

  load() {
    this.api.logs(PAGE, this.offset()).subscribe({
      next: (r) => { this.rows.set(r.items); this.total.set(r.total); this.error.set(''); },
      error: () => this.error.set('API injoignable ou clé invalide.'),
    });
  }
  go(delta: number) { this.offset.update((o) => Math.max(0, o + delta)); this.load(); }
  open(file: string) {
    this.api.captureImage(file).subscribe({
      next: (b) => {
        const u = URL.createObjectURL(b);
        window.open(u);
        setTimeout(() => URL.revokeObjectURL(u), 60_000); // l'onglet a eu le temps de charger l'image
      },
      error: () => this.error.set('Capture supprimée (rétention) ou introuvable.'),
    });
  }
}
