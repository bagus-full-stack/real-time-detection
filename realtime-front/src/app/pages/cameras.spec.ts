import { TestBed } from '@angular/core/testing';
import { NEVER, of } from 'rxjs';
import { Router } from '@angular/router';
import { ApiService } from '../api.service';
import { Cameras } from './cameras';

describe('Cameras', () => {
  afterEach(() => TestBed.resetTestingModule());

  it("interroge l'état de chaque caméra, sans empiler les requêtes", () => {
    globalThis.URL.revokeObjectURL = vi.fn();
    const status = vi.fn(() => NEVER); // ne répond jamais : la vignette reste « occupée »
    const fake = { cam: () => '', cameras: () => of(['entree', 'garage']), status, cameraFrame: vi.fn() };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: fake }] });
    const f = TestBed.createComponent(Cameras);
    f.detectChanges();
    f.componentInstance.tick();
    f.componentInstance.tick();
    expect(status.mock.calls).toEqual([['entree'], ['garage']]);
  });

  it("« Tout démarrer » lit l'état renvoyé par le serveur, pas un succès supposé", () => {
    globalThis.URL.revokeObjectURL = vi.fn();
    const start = vi.fn((_c: boolean, cam: string) =>
      of({ running: cam === 'entree', message: cam === 'entree' ? '' : '❌ modèle introuvable' }));
    const fake = { cam: () => '', cameras: () => of(['entree', 'garage']), status: vi.fn(() => NEVER), cameraFrame: vi.fn(), start };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: fake }] });
    const c = TestBed.createComponent(Cameras).componentInstance;
    c.ngOnInit();
    c.consent = true;
    c.startAll();
    expect(start.mock.calls.map((a) => a[1])).toEqual(['entree', 'garage']);
    expect(c.tiles().map((t) => t.running)).toEqual([true, false]);
    expect(c.tiles()[1].message).toContain('❌');
    c.ngOnDestroy();
  });
});
