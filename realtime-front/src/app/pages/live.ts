import { Component, ElementRef, OnDestroy, OnInit, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, Status } from '../api.service';

@Component({
  selector: 'app-live',
  imports: [FormsModule],
  template: `
    <div class="grid">
      <section class="card video">
        <span class="pill" [class.on]="streaming()">{{ streaming() ? 'EN DIRECT' : 'ARRÊTÉ' }}</span>
        <video #cam muted playsinline hidden></video>
        @if (streaming()) {
          <img [src]="frameUrl()" alt="Flux caméra" />
        } @else {
          <p>Caméra arrêtée.</p>
        }
      </section>

      <aside class="card">
        @let s = st();
        @if (s) {
          @if (!streaming()) {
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
          <select [value]="s.settings.model" (change)="set({ model: $any($event.target).value })">
            @for (m of s.models; track m) { <option [value]="m">{{ m }}</option> }
          </select>

          @if (streaming()) {
            <hr />
            <input placeholder="Nom à enregistrer" [(ngModel)]="newName" />
            <button (click)="capture()" [disabled]="!newName">Ajouter l'inconnu</button>
          }

          <hr />
          <p>{{ s.message }}</p>
          <div class="chips">
            @for (p of people(); track p[0]) { <span class="chip">#{{ p[0] }} {{ p[1] }}</span> }
            @for (e of stats(); track e[0]) { <span class="chip">{{ e[0] }} <b>{{ e[1] }}</b></span> }
          </div>
        }
        @if (error()) { <p class="err">{{ error() }}</p> }
      </aside>
    </div>
  `,
  styles: `
    .grid { display: grid; grid-template-columns: 3fr 1fr; gap: 1.25rem; }
    @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
    .video { position: relative; padding: .5rem; min-height: 380px; display: grid; place-items: center; color: var(--muted);
      background: #000; box-shadow: 0 0 80px rgb(124 92 255 / .18); }
    img { width: 100%; border-radius: 12px; display: block; }
    .pill { position: absolute; top: 1rem; left: 1rem; z-index: 1; font-size: .7rem; font-weight: 700; letter-spacing: .08em;
      padding: .25rem .65rem; border-radius: 99px; background: rgb(0 0 0 / .6); border: 1px solid var(--border); }
    .pill.on { color: var(--ok); } .pill.on::before { content: '● '; animation: blink 1.2s infinite; }
    @keyframes blink { 50% { opacity: .2; } }
    aside { display: grid; gap: .75rem; align-content: start; }
    .consent { font-size: .85rem; color: var(--muted); align-items: flex-start; }
    .chips { display: flex; flex-wrap: wrap; gap: .4rem; }
    .chip { padding: .2rem .65rem; border-radius: 99px; font-size: .8rem; background: rgb(124 92 255 / .18); border: 1px solid rgb(124 92 255 / .35); }
  `,
})
export class Live implements OnInit, OnDestroy {
  private api = inject(ApiService);
  st = signal<Status | null>(null);
  error = signal('');
  consent = false;
  newName = '';
  streaming = signal(false);
  frameUrl = signal('');
  private cam = viewChild.required<ElementRef<HTMLVideoElement>>('cam');
  private media?: MediaStream;
  private timer?: ReturnType<typeof setInterval>;

  people = () => Object.entries(this.st()?.people ?? {});
  stats = () => Object.entries(this.st()?.stats ?? {});

  ngOnInit() {
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 1000);
  }
  ngOnDestroy() { clearInterval(this.timer); this.halt(); }

  private apply = {
    next: (s: Status) => {
      this.st.set(s);
      this.error.set('');
    },
    error: (e: { status?: number; error?: { detail?: string } }) =>
      this.error.set(e.status === 403 ? 'Clé API invalide.' : (e.error?.detail ?? 'API injoignable.')),
  };

  refresh() { this.api.status().subscribe(this.apply); }
  /** La caméra est ouverte par le navigateur ; les images partent vers l'API pour analyse. */
  async start() {
    try {
      this.media = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 } });
    } catch {
      return this.error.set('Accès caméra refusé (HTTPS ou localhost requis).');
    }
    this.api.start(this.consent).subscribe({
      next: (s) => {
        this.apply.next(s);
        const v = this.cam().nativeElement;
        v.srcObject = this.media!;
        v.play().then(() => { this.streaming.set(true); this.loop(); });
      },
      error: (e) => { this.halt(); this.apply.error(e); },
    });
  }
  stop() { this.halt(); this.api.stop().subscribe(this.apply); }

  private halt() {
    this.streaming.set(false);
    this.media?.getTracks().forEach((t) => t.stop());
    this.media = undefined;
  }

  private loop() {
    if (!this.streaming()) return;
    const v = this.cam().nativeElement;
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d')!.drawImage(v, 0, 0);
    const t0 = performance.now();
    c.toBlob((blob) => {
      if (!blob) return this.loop();
      this.api.frame(blob).subscribe({
        next: (img) => {
          const old = this.frameUrl();
          this.frameUrl.set(URL.createObjectURL(img));
          if (old) URL.revokeObjectURL(old);
          setTimeout(() => this.loop(), Math.max(0, 100 - (performance.now() - t0))); // ~10 img/s max
        },
        error: (e) => { this.halt(); this.apply.error(e); },
      });
    }, 'image/jpeg', 0.7);
  }
  set(s: Parameters<ApiService['settings']>[0]) { this.api.settings(s).subscribe(this.apply); }
  capture() {
    this.api.capture(this.newName).subscribe({ next: () => (this.newName = ''), error: this.apply.error });
  }
}
