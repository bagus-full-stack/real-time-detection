import { Routes } from '@angular/router';
import { Faces } from './pages/faces';
import { Live } from './pages/live';
import { Logs } from './pages/logs';

export const routes: Routes = [
  { path: '', component: Live },
  { path: 'galerie', component: Faces },
  { path: 'logs', component: Logs },
  { path: '**', redirectTo: '' },
];
