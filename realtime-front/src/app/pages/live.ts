import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, Status } from '../api.service';

@Component({
  selector: 'app-live',
  imports: [FormsModule],
  template: `
    <div class="grid">
      <section class="card video">
        @if (st()?.running) {
          <img [src]="streamUrl()" alt="Flux caméra" />
        } @else {
          <p>Caméra arrêtée.</p>
        }
      </section>

      <aside class="card">
        @let s = st();
        @if (s) {
          @if (!s.running) {
            <label class="consent">
              <input type="checkbox" [(ngModel)]="consent" />
              Les personnes filmées sont informées et ont consenti. Les logs sont conservés {{ s.retention_days }} jours.
            </label>
            <button (click)="start()" [disabled]="!consent">Démarrer</button>
          } @else {
            <button class="danger" (click)="stop()">Arrêter</button>
          }

          <hr />
          <label><input type="checkbox" [checked]="s.settings.tracking" (change)="set({ tracking: $any($event.target).checked })" /> Tracking</label>
          <label><input type="checkbox" [checked]="s.settings.face_rec" [disabled]="!s.settings.deepface" (change)="set({ face_rec: $any($event.target).checked })" /> Reconnaissance faciale</label>
          <label><input type="checkbox" [checked]="s.settings.hd" (change)="set({ hd: $any($event.target).checked })" /> HD (lent)</label>
          <select [value]="s.settings.model" (change)="set({ model: $any($event.target).value })">
            @for (m of s.models; track m) { <option [value]="m">{{ m }}</option> }
          </select>

          @if (s.running) {
            <hr />
            <input placeholder="Nom à enregistrer" [(ngModel)]="newName" />
            <button (click)="capture()" [disabled]="!newName">Ajouter l'inconnu</button>
          }

          <hr />
          <p>{{ s.message }}</p>
          @for (p of people(); track p[0]) { <div>• #{{ p[0] }} {{ p[1] }}</div> }
          @for (e of stats(); track e[0]) { <div>{{ e[0] }} : <b>{{ e[1] }}</b></div> }
        }
        @if (error()) { <p class="err">{{ error() }}</p> }
      </aside>
    </div>
  `,
  styles: `
    .grid { display: grid; grid-template-columns: 3fr 1fr; gap: 1rem; }
    .video { background: #1a1a1a; color: #888; min-height: 360px; display: grid; place-items: center; }
    img { width: 100%; border-radius: 4px; }
    aside { display: grid; gap: .5rem; align-content: start; }
    .consent { font-size: .85rem; }
  `,
})
export class Live implements OnInit, OnDestroy {
  private api = inject(ApiService);
  st = signal<Status | null>(null);
  error = signal('');
  consent = false;
  newName = '';
  streamUrl = signal('');
  private timer?: ReturnType<typeof setInterval>;

  people = () => Object.entries(this.st()?.people ?? {});
  stats = () => Object.entries(this.st()?.stats ?? {});

  ngOnInit() {
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 1000);
  }
  ngOnDestroy() { clearInterval(this.timer); }

  private apply = {
    next: (s: Status) => {
      if (s.running && !this.st()?.running) this.streamUrl.set(this.api.streamUrl());
      this.st.set(s);
      this.error.set('');
    },
    error: (e: { status?: number; error?: { detail?: string } }) =>
      this.error.set(e.status === 403 ? 'Clé API invalide.' : (e.error?.detail ?? 'API injoignable.')),
  };

  refresh() { this.api.status().subscribe(this.apply); }
  start() { this.api.start(this.consent).subscribe(this.apply); }
  stop() { this.api.stop().subscribe(this.apply); }
  set(s: Parameters<ApiService['settings']>[0]) { this.api.settings(s).subscribe(this.apply); }
  capture() {
    this.api.capture(this.newName).subscribe({ next: () => (this.newName = ''), error: this.apply.error });
  }
}
