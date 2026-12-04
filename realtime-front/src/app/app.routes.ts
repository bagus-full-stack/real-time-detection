import { Routes } from '@angular/router';
import { Faces } from './pages/faces';
import { Live } from './pages/live';
import { Logs } from './pages/logs';
import { StatsPage } from './pages/stats';

export const routes: Routes = [
  { path: '', component: Live },
  { path: 'galerie', component: Faces },
  { path: 'logs', component: Logs },
  { path: 'stats', component: StatsPage },
  { path: '**', redirectTo: '' },
];
