import { Component, OnInit, inject, signal } from '@angular/core';
import { ApiService, Presence, Stats } from '../api.service';

@Component({
  selector: 'app-stats',
  template: `
    <h2>Statistiques</h2>
    @if (error()) { <p class="err">{{ error() }}</p> }
    @if (s(); as st) {
      <p>{{ st.total }} détections enregistrées.</p>
      <section class="card">
        <h3>Par heure de la journée</h3>
        <div class="bars">
          @for (v of st.by_hour; track $index) {
            <div class="col" [title]="v + ' à ' + $index + ' h'"><i [style.height.%]="pct(v, st.by_hour)"></i><small>{{ $index }}</small></div>
          }
        </div>
      </section>
      <section class="card">
        <h3>Présence (première et dernière détection)
          <button class="warn" (click)="exportCsv()" [disabled]="!presence().length">Exporter CSV</button>
        </h3>
        <table>
          <thead><tr><th>Date</th><th>Nom</th><th>Arrivée</th><th>Départ</th></tr></thead>
          <tbody>
            @for (p of presence(); track p.date + p.nom) {
              <tr><td>{{ p.date }}</td><td>{{ p.nom }}</td><td>{{ p.arrivee }}</td><td>{{ p.depart }}</td></tr>
            } @empty { <tr><td colspan="4">Aucune personne reconnue pour le moment.</td></tr> }
          </tbody>
        </table>
      </section>
      <div class="two">
        <section class="card">
          <h3>Par jour (30 derniers)</h3>
          @for (d of entries(st.by_day); track d[0]) {
            <div class="line"><span>{{ d[0] }}</span><i [style.width.%]="pct(d[1], values(st.by_day))"></i><b>{{ d[1] }}</b></div>
          } @empty { <p>Aucune donnée.</p> }
        </section>
        <section class="card">
          <h3>Par personne</h3>
          @for (d of entries(st.by_name); track d[0]) {
            <div class="line"><span>{{ d[0] }}</span><i [style.width.%]="pct(d[1], values(st.by_name))"></i><b>{{ d[1] }}</b></div>
          } @empty { <p>Aucune donnée.</p> }
        </section>
      </div>
    }
  `,
  styles: `
    section { margin-bottom: 1.25rem; }
    h3 { margin: 0 0 .8rem; font-size: 1rem; color: var(--muted); display: flex; justify-content: space-between; align-items: center; }
    table { width: 100%; border-collapse: collapse; }
    td, th { padding: .45rem .5rem; text-align: left; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-size: .75rem; text-transform: uppercase; }
    .bars { display: grid; grid-template-columns: repeat(24, 1fr); gap: 4px; height: 160px; align-items: end; }
    .col { display: grid; height: 100%; align-items: end; justify-items: center; }
    .col i { width: 100%; min-height: 2px; border-radius: 4px 4px 0 0; background: linear-gradient(var(--accent2), var(--accent)); }
    small { color: var(--muted); font-size: .65rem; }
    .two { display: grid; grid-template-columns: 1fr 1fr; gap: 1.25rem; }
    @media (max-width: 800px) { .two { grid-template-columns: 1fr; } }
    .line { display: grid; grid-template-columns: 7rem 1fr 2.5rem; gap: .6rem; align-items: center; margin: .3rem 0; }
    .line i { height: 10px; min-width: 2px; border-radius: 99px; background: linear-gradient(90deg, var(--accent), var(--accent2)); }
    .line b { text-align: right; }
  `,
})
export class StatsPage implements OnInit {
  private api = inject(ApiService);
  s = signal<Stats | null>(null);
  presence = signal<Presence[]>([]);
  error = signal('');

  ngOnInit() {
    this.api.stats().subscribe({ next: (r) => this.s.set(r), error: () => this.error.set('API injoignable.') });
    this.api.presence().subscribe((p) => this.presence.set(p));
  }
  /** CSV avec ';' et BOM : s'ouvre directement dans Excel en français. */
  exportCsv() {
    const rows = [['Date', 'Nom', 'Arrivée', 'Départ'], ...this.presence().map((p) => [p.date, p.nom, p.arrivee, p.depart])];
    const text = '\uFEFF' + rows.map((r) => r.map((c) => `"${c.replace(/"/g, '""')}"`).join(';')).join('\r\n');
    const u = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = u; a.download = 'presence.csv'; a.click();
    URL.revokeObjectURL(u);
  }
  entries = (o: Record<string, number>) => Object.entries(o);
  values = (o: Record<string, number>) => Object.values(o);
  pct = (v: number, all: number[]) => (v / Math.max(1, ...all)) * 100;
}
