import { TestBed } from '@angular/core/testing';
import { DialogService } from './dialog.service';

describe('DialogService', () => {
  const svc = () => TestBed.inject(DialogService);

  it('confirm résout false si on annule, true si on valide', async () => {
    const a = svc().confirm('Supprimer ?', 'Oui');
    svc().close(false);
    expect(await a).toBe(false);
    const b = svc().confirm('Supprimer ?', 'Oui');
    svc().close(true);
    expect(await b).toBe(true);
    expect(svc().state()).toBeNull();
  });

  it('ask rend le texte saisi, ou null si on annule', async () => {
    const a = svc().ask('Nom ?', 'Bob');
    svc().state()!.input = 'Eve'; // ce que fait le champ de saisie
    svc().close(true);
    expect(await a).toBe('Eve');
    const b = svc().ask('Nom ?', 'Bob');
    svc().close(false);
    expect(await b).toBeNull();
  });
});
