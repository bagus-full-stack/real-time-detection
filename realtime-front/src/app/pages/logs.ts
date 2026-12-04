import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiService, LogRow } from '../api.service';

const PAGE = 25;

@Component({
  selector: 'app-logs',
  template: `
    <h2>Historique ({{ total() }})</h2>
    @if (error()) { <p class="err">{{ error() }}</p> }
    <table class="card">
      <thead><tr><th>Date</th><th>Heure</th><th>Nom</th><th>Détails</th><th>Preuve</th></tr></thead>
      <tbody>
        @for (r of rows(); track r.Image_Preuve) {
          <tr>
            <td>{{ r.Date }}</td><td>{{ r.Heure }}</td><td>{{ r.Nom }}</td><td>{{ r.Details }}</td>
            <td><button (click)="open(r.Image_Preuve)">Voir</button></td>
          </tr>
        }
      </tbody>
    </table>
    <p>
      <button (click)="go(-PAGE)" [disabled]="offset() === 0">Précédent</button>
      <button (click)="go(PAGE)" [disabled]="offset() + PAGE >= total()">Suivant</button>
    </p>
  `,
  styles: `
    table { width: 100%; border-collapse: collapse; }
    th { color: var(--muted); font-size: .75rem; text-transform: uppercase; letter-spacing: .06em; }
    td, th { padding: .65rem .5rem; text-align: left; border-bottom: 1px solid var(--border); }
    tbody tr:hover { background: rgb(255 255 255 / .04); }
    p { display: flex; gap: .5rem; }
  `,
})
export class Logs implements OnInit {
  private api = inject(ApiService);
  readonly PAGE = PAGE;
  rows = signal<LogRow[]>([]);
  total = signal(0);
  offset = signal(0);
  error = signal('');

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
      next: (b) => window.open(URL.createObjectURL(b)),
      error: () => this.error.set('Capture supprimée (rétention) ou introuvable.'),
    });
  }
}
