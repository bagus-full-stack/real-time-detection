import { TestBed } from '@angular/core/testing';
import { NEVER, of } from 'rxjs';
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
});
