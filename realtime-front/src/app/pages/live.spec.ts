import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';
import { ApiService, Status } from '../api.service';
import { Live } from './live';

const status = { running: false, message: '', stats: {}, people: {}, retention_days: 30, models: [],
  settings: { zones: [], lines: [] } } as unknown as Status;

function setup(api: Partial<Record<keyof ApiService, unknown>>) {
  const fake = { cam: () => '', cameras: () => of([]), status: () => of(status), ...api };
  TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: fake }] });
  const f = TestBed.createComponent(Live);
  f.detectChanges();
  return { f, c: f.componentInstance };
}

describe('Live', () => {
  afterEach(() => TestBed.resetTestingModule()); // ngOnDestroy arrête le sondage

  it("l'erreur d'une action reste affichée après un sondage réussi, puis disparaît à l'action suivante", () => {
    const { c } = setup({ settings: () => throwError(() => ({ error: { detail: 'boom' } })) });
    c.set({ tracking: false });
    expect(c.error()).toBe('boom');
    c.refresh(); // le sondage de 1 s ne doit pas l'effacer
    expect(c.error()).toBe('boom');
    (TestBed.inject(ApiService) as unknown as { settings: unknown }).settings = () => of(status);
    c.set({ tracking: true });
    expect(c.error()).toBe('');
  });

  it("une erreur de sondage disparaît quand l'API revient", () => {
    const { c } = setup({ status: () => throwError(() => ({ status: 500 })) });
    expect(c.error()).toBe('API injoignable.');
    (TestBed.inject(ApiService) as unknown as { status: unknown }).status = () => of(status);
    c.refresh();
    expect(c.error()).toBe('');
  });

  it("« Inverser » échange les extrémités de la ligne choisie et garde le reste", () => {
    const line = { name: 'porte', a: [.5, 0], b: [.5, 1] }, other = { name: 'fond', a: [0, .5], b: [1, .5] };
    const zone = { name: 'z', rect: [0, 0, .5, .5] };
    const withAreas = { ...status, settings: { zones: [zone], lines: [line, other] } } as unknown as Status;
    const setAreas = vi.fn(() => of(withAreas));
    const { c } = setup({ status: () => of(withAreas), setAreas });
    c.flip('porte');
    expect(setAreas).toHaveBeenCalledWith([zone], [{ ...line, a: [.5, 1], b: [.5, 0] }, other]);
  });
});
