import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { ApiService } from '../api.service';
import { Faces } from './faces';

describe('Faces', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('ne retélécharge pas une image déjà chargée', () => {
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:x');
    globalThis.URL.revokeObjectURL = vi.fn();
    const faceImage = vi.fn(() => of(new Blob(['x'])));
    const fake = { faces: () => of(['Bob']), watchlist: () => of([]), unknowns: () => of([]), faceImage };
    TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: fake }] });
    const c = TestBed.createComponent(Faces).componentInstance;
    c.load();
    c.load();
    expect(faceImage).toHaveBeenCalledTimes(1);
  });
});
