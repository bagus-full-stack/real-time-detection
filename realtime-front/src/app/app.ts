import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { ApiService } from './api.service';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, FormsModule],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {
  api = inject(ApiService);
  draft = '';
  error = signal('');

  /** Enregistre la clé puis la vérifie tout de suite : un appel refusé la fait oublier (voir l'intercepteur). */
  login() {
    this.api.setKey(this.draft);
    this.api.status().subscribe({
      next: () => { this.draft = ''; this.error.set(''); },
      error: (e) => this.error.set(e.status === 403 ? 'Clé API invalide.' : 'API injoignable.'),
    });
  }
}
