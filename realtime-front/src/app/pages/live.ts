import { Component, ElementRef, OnDestroy, OnInit, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, Line, SettingsPatch, Status, Zone } from '../api.service';
import { DialogService } from '../dialog.service';

type Box = { x1: number; y1: number; x2: number; y2: number };
const clamp = (v: number) => Math.min(1, Math.max(0, v));
/** Zones et lignes prédéfinies : alternative au tracé à la souris (clavier, lecteur d'écran). Fractions de l'image. */
const PRESETS: Record<string, { zone?: Zone; line?: Line }> = {
  left: { zone: { name: 'Moitié gauche', rect: [0, 0, .5, 1] } }, right: { zone: { name: 'Moitié droite', rect: [.5, 0, 1, 1] } },
  top: { zone: { name: 'Moitié haute', rect: [0, 0, 1, .5] } }, bottom: { zone: { name: 'Moitié basse', rect: [0, .5, 1, 1] } },
  center: { zone: { name: 'Centre', rect: [.25, .25, .75, .75] } },
  vline: { line: { name: 'Ligne verticale', a: [.5, 0], b: [.5, 1] } }, hline: { line: { name: 'Ligne horizontale', a: [0, .5], b: [1, .5] } },
};

@Component({
  selector: 'app-live',
  imports: [FormsModule],
  template: `
    <h1 class="sr">Détection en direct</h1>
    <div class="grid">
      <section class="card video">
        <span class="pill" [class.on]="streaming()">{{ streaming() ? 'EN DIRECT' : 'ARRÊTÉ' }}</span>
        <video #cam muted playsinline hidden></video>
        @if (streaming()) {
          <div class="stage" [class.draw]="mode()" (pointerdown)="dragStart($event)" (pointermove)="dragMove($event)" (pointerup)="dragEnd()">
            <img [src]="frameUrl()" [alt]="'Flux caméra annoté. ' + summary()" draggable="false" />
            @if (sel(); as r) {
              @if (mode() === 'line') {
                <svg class="ov" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
                  <line [attr.x1]="r.x1" [attr.y1]="r.y1" [attr.x2]="r.x2" [attr.y2]="r.y2" />
                </svg>
              } @else {
                <div class="sel" [style.left.%]="r.x1 * 100" [style.top.%]="r.y1 * 100"
                     [style.width.%]="(r.x2 - r.x1) * 100" [style.height.%]="(r.y2 - r.y1) * 100"></div>
              }
            }
          </div>
        } @else {
          <p>Caméra arrêtée.</p>
        }
      </section>

      <aside class="card">
        @let s = st();
        @if (s) {
          @if (!s.running && !streaming()) {
            <label class="field">Source
              <select [ngModel]="api.cam()" (ngModelChange)="pick($event)">
                <option value="">Ma caméra (navigateur)</option>
                @for (c of cams(); track c) { <option [value]="c">{{ c }}</option> }
              </select>
            </label>
            @if (!api.cam()) {
              <label class="field">Caméra
                <select [(ngModel)]="facing">
                  <option value="user">Avant</option>
                  <option value="environment">Arrière</option>
                </select>
              </label>
            }
            <label class="consent">
              <input type="checkbox" [(ngModel)]="consent" />
              Les personnes filmées sont informées et ont consenti. Les logs sont conservés {{ s.retention_days }} jours.
            </label>
            <div class="actions">
              <button (click)="start()" [disabled]="!consent" [attr.aria-describedby]="consent ? null : 'why'">Démarrer</button>
              @if (!consent) { <small id="why" class="hint">Cochez la case ci-dessus pour démarrer.</small> }
            </div>
          } @else {
            <div class="actions"><button class="danger" (click)="stop()">Arrêter</button></div>
          }

          <p class="status" role="status" aria-live="polite">{{ s.message }}</p>
          @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
          <div class="chips">
            @for (p of people(); track p[0]) { <span class="chip">#{{ p[0] }} {{ p[1] }}</span> }
            @for (e of stats(); track e[0]) { <span class="chip">{{ e[0] }} <b>{{ e[1] }}</b></span> }
          </div>

          @if (streaming()) {
            <hr />
            <div class="row">
              @if (mode()) {
                <button class="warn" (click)="mode.set(null)">Annuler le tracé</button>
              } @else {
                <button class="warn" (click)="mode.set('zone')" [disabled]="s.settings.zones.length >= s.max_zones">Ajouter une zone</button>
                <button class="warn" (click)="mode.set('line')" [disabled]="s.settings.lines.length >= s.max_lines">Ajouter une ligne</button>
              }
            </div>
            @if (mode() === 'zone') { <p class="hint">Trace un rectangle sur l'image.</p> }
            @if (mode() === 'line') { <p class="hint">Trace la ligne que les personnes traversent. La flèche sur l'image indique le sens « entrée ».</p> }
            <select aria-label="Zone ou ligne prédéfinie (alternative au tracé)" (change)="preset($any($event.target))">
              <option value="">Zone ou ligne prédéfinie…</option>
              <option value="left">Zone : moitié gauche</option><option value="right">Zone : moitié droite</option>
              <option value="top">Zone : moitié haute</option><option value="bottom">Zone : moitié basse</option>
              <option value="center">Zone : centre</option>
              <option value="vline">Ligne : verticale</option><option value="hline">Ligne : horizontale</option>
            </select>
            @for (z of s.settings.zones; track z.name) {
              <div class="area">
                <span>Zone · {{ z.name }}</span>
                <button class="warn" (click)="removeZone(z.name)" [attr.aria-label]="'Supprimer la zone ' + z.name">Supprimer</button>
              </div>
            }
            @for (l of s.settings.lines; track l.name) {
              <div class="area">
                <span>Ligne · {{ l.name }}</span>
                <span class="row">
                  <button class="warn" (click)="flip(l.name)" [attr.aria-label]="'Inverser le sens de la ligne ' + l.name">Inverser</button>
                  <button class="warn" (click)="removeLine(l.name)" [attr.aria-label]="'Supprimer la ligne ' + l.name">Supprimer</button>
                </span>
              </div>
            }
            <div class="row">
              <input placeholder="Nom à enregistrer" aria-label="Nom à enregistrer" [(ngModel)]="newName" />
              <button class="warn" (click)="capture()" [disabled]="!newName">Ajouter une photo</button>
            </div>
          }

          <hr />
          <label><input type="checkbox" [checked]="s.settings.tracking" (change)="set({ tracking: $any($event.target).checked })" /> Suivi des personnes</label>
          <label><input type="checkbox" [checked]="s.settings.face_rec" [disabled]="!s.settings.deepface" (change)="set({ face_rec: $any($event.target).checked })" /> Reconnaissance faciale</label>

          <details>
            <summary>Réglages avancés</summary>
            <div class="adv">
              <label class="field">Modèle de détection
                <select [value]="s.settings.model" (change)="set({ model: $any($event.target).value })">
                  @for (m of s.models; track m) { <option [value]="m">{{ m }}</option> }
                </select>
              </label>
              @if (s.settings.deepface) {
                <label class="field">Modèle de reconnaissance
                  <select [value]="s.settings.face_model" (change)="set({ face_model: $any($event.target).value })">
                    @for (m of s.settings.face_models; track m) { <option [value]="m">{{ m }}</option> }
                  </select>
                </label>
                <label class="field">Seuil de reconnaissance : {{ s.settings.face_threshold }}
                  <input type="range" min="0.1" max="0.8" step="0.01" [value]="s.settings.face_threshold"
                         (change)="set({ face_threshold: +$any($event.target).value })" />
                  <small class="hint">Plus bas = plus strict : moins de faux noms, plus d'« Inconnu ».</small>
                </label>
                <label><input type="checkbox" [checked]="s.settings.anti_spoofing" (change)="set({ anti_spoofing: $any($event.target).checked })" /> Refuser les photos et écrans présentés à la caméra</label>
                <label><input type="checkbox" [checked]="s.settings.keep_unknowns" (change)="set({ keep_unknowns: $any($event.target).checked })" /> Garder les inconnus récents (3 jours)</label>
              }
              <label><input type="checkbox" [checked]="s.settings.blur_captures" (change)="set({ blur_captures: $any($event.target).checked })" /> Flouter les visages des captures</label>
              <label class="field" for="ret">Conserver les logs (jours)</label>
              <div class="row">
                <input id="ret" type="number" min="1" max="365" [(ngModel)]="retention" />
                <button class="warn" (click)="saveRetention()">Enregistrer</button>
              </div>
            </div>
          </details>
        }
      </aside>
    </div>
  `,
  styles: `
    .grid { display: grid; grid-template-columns: minmax(0, 2.2fr) minmax(280px, 1fr); gap: 1.25rem; align-items: start; }
    @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
    .video { position: relative; padding: .5rem; min-height: 380px; display: grid; place-items: center; color: var(--muted); background: #000; }
    .stage { position: relative; width: 100%; touch-action: none; user-select: none; }
    .stage.draw { cursor: crosshair; }
    img { width: 100%; border-radius: 10px; display: block; }
    .ov { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
    .ov line { stroke: var(--accent2); stroke-width: 3; stroke-dasharray: 8 5; vector-effect: non-scaling-stroke; }
    .area { display: flex; justify-content: space-between; align-items: center; gap: .5rem; }
    .sel { position: absolute; border: 2px dashed var(--accent2); background: rgb(34 211 238 / .15); pointer-events: none; }
    .pill { position: absolute; top: 1rem; left: 1rem; z-index: 1; font-size: .7rem; font-weight: 700; letter-spacing: .08em;
      padding: .25rem .65rem; border-radius: 99px; background: rgb(0 0 0 / .7); border: 1px solid var(--border); }
    .pill.on { color: var(--ok); } .pill.on::before { content: '● '; animation: blink 1.2s infinite; }
    @keyframes blink { 50% { opacity: .2; } }
    aside { position: relative; display: grid; gap: .75rem; align-content: start; }
    aside p { margin: 0; }
    .status { color: var(--muted); }
    .status:empty { position: absolute; } /* sans message : ni hauteur ni espace, mais la zone reste annoncée */
    .field { display: grid; gap: .3rem; color: var(--muted); font-size: .85rem; }
    .row { display: flex; gap: .5rem; }
    .consent { font-size: .85rem; color: var(--muted); align-items: flex-start; }
    .chips { display: flex; flex-wrap: wrap; gap: .4rem; }
    .chip { padding: .2rem .65rem; border-radius: 99px; font-size: .8rem; background: rgb(124 92 255 / .18); border: 1px solid rgb(124 92 255 / .35); }
    summary { cursor: pointer; min-height: var(--tap); display: flex; align-items: center; color: var(--muted); font-weight: 600; }
    .adv { display: grid; gap: .75rem; padding-top: .5rem; }
    .actions { display: grid; gap: .4rem; }
    /* mobile : le bouton principal reste à portée du pouce */
    @media (max-width: 900px) {
      .actions { position: sticky; bottom: 0; z-index: 5; padding: .6rem 0; background: var(--surface); }
      .actions button { width: 100%; }
    }
  `,
})
export class Live implements OnInit, OnDestroy {
  api = inject(ApiService);
  private dialog = inject(DialogService);
  st = signal<Status | null>(null);
  error = signal('');
  cams = signal<string[]>([]);
  consent = false;
  newName = '';
  facing: 'user' | 'environment' = 'user';
  retention = 0;
  streaming = signal(false);
  frameUrl = signal('');
  mode = signal<'zone' | 'line' | null>(null); // ce qu'on est en train de tracer
  private drag = signal<Box | null>(null);
  sel = () => this.drag();
  private cam = viewChild.required<ElementRef<HTMLVideoElement>>('cam');
  private media?: MediaStream;
  private timer?: ReturnType<typeof setInterval>;
  private pollFailed = false;

  people = () => Object.entries(this.st()?.people ?? {});
  stats = () => Object.entries(this.st()?.stats ?? {});
  summary = () => this.stats().map((e) => `${e[0]} ${e[1]}`).join(', ');

  ngOnInit() {
    this.api.cameras().subscribe((c) => this.cams.set(c));
    this.refresh();
    // onglet caché : pas de sondage, sauf si une session tourne (alertes, flux)
    this.timer = setInterval(() => { if (!document.hidden || this.streaming()) this.refresh(); }, 1000);
  }
  ngOnDestroy() {
    clearInterval(this.timer);
    URL.revokeObjectURL(this.frameUrl());
    // caméra du navigateur : plus d'images = plus de session. Une caméra IP continue (alertes en arrière-plan).
    if (this.streaming() && !this.api.cam()) this.api.stop().subscribe();
    this.halt();
  }

  private apply = {
    next: (s: Status) => {
      if (!this.retention) this.retention = s.retention_days;
      this.st.set(s);
      if (this.api.cam()) { // caméra IP : on (re)branche l'affichage sur la session serveur
        if (s.running && !this.streaming()) { this.streaming.set(true); this.loopIp(); }
        if (!s.running && this.streaming()) this.halt();
      }
    },
    error: (e: { status?: number; error?: { detail?: string } }) =>
      this.error.set(e.status === 401 ? '' : (e.error?.detail ?? 'API injoignable.')),
  };
  /** Réponse à une action de l'utilisateur : efface l'erreur précédente. Le sondage, lui, ne l'efface pas. */
  private act = { next: (s: Status) => { this.error.set(''); this.apply.next(s); }, error: this.apply.error };

  refresh() {
    this.api.status().subscribe({
      next: (s) => {
        this.apply.next(s);
        if (this.pollFailed) { this.pollFailed = false; this.error.set(''); } // l'API est revenue
      },
      error: (e) => { this.pollFailed = true; this.apply.error(e); },
    });
  }
  pick(cam: string) { this.api.cam.set(cam); this.retention = 0; this.refresh(); }

  /** Caméra du navigateur : les images partent vers l'API pour analyse. Caméra IP : le serveur lit le flux. */
  async start() {
    if (!this.api.cam()) {
      try {
        this.media = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: this.facing } });
      } catch {
        return this.error.set('Accès caméra refusé (HTTPS ou localhost requis).');
      }
    }
    this.api.start(this.consent).subscribe({
      next: (s) => {
        this.error.set('');
        this.apply.next(s);
        if (!s.running) { this.halt(); return this.error.set(s.message || 'Démarrage impossible.'); }
        if (this.api.cam()) return; // apply.next a branché l'affichage
        const v = this.cam().nativeElement;
        v.srcObject = this.media!;
        v.play().then(() => { this.streaming.set(true); this.loop(); });
      },
      error: (e) => { this.halt(); this.apply.error(e); },
    });
  }
  stop() { this.halt(); this.api.stop().subscribe(this.act); }

  private halt() {
    this.streaming.set(false);
    this.mode.set(null);
    this.media?.getTracks().forEach((t) => t.stop());
    this.media = undefined;
  }

  private showFrame(img: Blob) {
    const old = this.frameUrl();
    this.frameUrl.set(URL.createObjectURL(img));
    if (old) URL.revokeObjectURL(old);
  }

  private loop() {
    if (!this.streaming()) return;
    const v = this.cam().nativeElement;
    if (!v.videoWidth) return void setTimeout(() => this.loop(), 100); // la vidéo n'a pas encore de dimensions
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d')!.drawImage(v, 0, 0);
    const t0 = performance.now();
    c.toBlob((blob) => {
      if (!blob) return void setTimeout(() => this.loop(), 100);
      this.api.frame(blob).subscribe({
        next: (img) => {
          this.showFrame(img);
          setTimeout(() => this.loop(), Math.max(0, 100 - (performance.now() - t0))); // ~10 img/s max
        },
        error: (e) => { if (!this.streaming()) return; this.halt(); this.apply.error(e); },
      });
    }, 'image/jpeg', 0.7);
  }

  private loopIp() {
    if (!this.streaming() || !this.api.cam()) return;
    this.api.cameraFrame().subscribe({
      next: (img) => {
        if (img.size) this.showFrame(img); // 204 = pas encore d'image
        setTimeout(() => this.loopIp(), 200);
      },
      error: (e) => { this.halt(); this.apply.error(e); },
    });
  }

  // ── zone : on la trace à la souris ou au doigt sur l'image, ou on choisit une zone prédéfinie ──
  private pos(e: PointerEvent) {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) };
  }
  dragStart(e: PointerEvent) {
    if (!this.mode()) return;
    const p = this.pos(e);
    this.drag.set({ x1: p.x, y1: p.y, x2: p.x, y2: p.y });
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }
  dragMove(e: PointerEvent) {
    const d = this.drag();
    if (d) { const p = this.pos(e); this.drag.set({ ...d, x2: p.x, y2: p.y }); }
  }
  async dragEnd() {
    const d = this.drag(), mode = this.mode(), set = this.st()?.settings;
    this.drag.set(null);
    this.mode.set(null);
    if (!d || !mode || !set) return;
    if (mode === 'zone') {
      const [x1, x2] = [Math.min(d.x1, d.x2), Math.max(d.x1, d.x2)];
      const [y1, y2] = [Math.min(d.y1, d.y2), Math.max(d.y1, d.y2)];
      if (x2 - x1 < 0.02 || y2 - y1 < 0.02) return; // simple clic : pas de zone
      const name = await this.dialog.ask('Nom de la zone :', `Zone ${set.zones.length + 1}`, 'Ajouter');
      if (name) this.putAreas([...set.zones, { name, rect: [x1, y1, x2, y2] }], set.lines);
    } else {
      if (Math.hypot(d.x2 - d.x1, d.y2 - d.y1) < 0.03) return;
      const name = await this.dialog.ask('Nom de la ligne :', `Ligne ${set.lines.length + 1}`, 'Ajouter');
      if (name) this.putAreas(set.zones, [...set.lines, { name, a: [d.x1, d.y1], b: [d.x2, d.y2] }]);
    }
  }
  preset(el: HTMLSelectElement) {
    const p = PRESETS[el.value], set = this.st()?.settings;
    el.value = ''; // le menu redevient « prédéfinie… »
    if (!p || !set) return;
    if (p.zone) this.putAreas([...set.zones, p.zone], set.lines);
    else this.putAreas(set.zones, [...set.lines, p.line!]);
  }
  removeZone(name: string) { const s = this.st()!.settings; this.putAreas(s.zones.filter((z) => z.name !== name), s.lines); }
  removeLine(name: string) { const s = this.st()!.settings; this.putAreas(s.zones, s.lines.filter((l) => l.name !== name)); }
  /** Inverser le sens « entrée » = échanger les deux extrémités. */
  flip(name: string) { const s = this.st()!.settings; this.putAreas(s.zones, s.lines.map((l) => (l.name === name ? { ...l, a: l.b, b: l.a } : l))); }
  private putAreas(zones: Zone[], lines: Line[]) { this.api.setAreas(zones, lines).subscribe(this.act); }

  set(s: SettingsPatch) { this.api.settings(s).subscribe(this.act); }
  saveRetention() {
    this.api.setRetention(this.retention).subscribe({ next: () => { this.error.set(''); this.refresh(); }, error: (e) => this.apply.error(e) });
  }
  capture() {
    this.api.capture(this.newName).subscribe({ next: () => (this.newName = ''), error: this.apply.error });
  }
}
