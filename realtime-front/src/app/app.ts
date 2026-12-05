import { Component, ElementRef, effect, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { ApiService } from './api.service';
import { DialogService } from './dialog.service';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, FormsModule],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {
  api = inject(ApiService);
  dialog = inject(DialogService);
  draft = '';
  error = signal('');
  private dlg = viewChild<ElementRef<HTMLDialogElement>>('dlg');

  constructor() {
    // la boîte est modale (focus piégé, Échap) dès qu'elle apparaît
    effect(() => {
      const el = this.dlg()?.nativeElement;
      if (el && !el.open) el.showModal();
    });
  }

  /** Enregistre la clé puis la vérifie tout de suite : un appel refusé la fait oublier (voir l'intercepteur). */
  login() {
    this.api.setKey(this.draft);
    this.api.status().subscribe({
      next: () => { this.draft = ''; this.error.set(''); },
      error: (e) => this.error.set(e.status === 403 ? 'Clé API invalide.' : 'API injoignable.'),
    });
  }
}
