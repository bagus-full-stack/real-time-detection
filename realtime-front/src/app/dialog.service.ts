import { Injectable, signal } from '@angular/core';

export interface DialogState {
  text: string;
  ok: string;
  danger?: boolean;
  input?: string; // défini = boîte de saisie
  resolve: (v: boolean | string | null) => void;
}

/** Remplace confirm() et prompt() : la boîte est affichée par le composant racine. */
@Injectable({ providedIn: 'root' })
export class DialogService {
  state = signal<DialogState | null>(null);

  confirm(text: string, ok: string, danger = false) {
    return new Promise<boolean>((r) => this.state.set({ text, ok, danger, resolve: (v) => r(v === true) }));
  }
  ask(text: string, initial: string, ok = 'Valider') {
    return new Promise<string | null>((r) =>
      this.state.set({ text, ok, input: initial, resolve: (v) => r(typeof v === 'string' ? v : null) }));
  }
  close(ok: boolean) {
    const d = this.state();
    if (!d) return;
    this.state.set(null);
    d.resolve(d.input === undefined ? ok : ok ? d.input : null);
  }
}
