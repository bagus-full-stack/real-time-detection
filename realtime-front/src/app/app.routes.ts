import { Routes } from '@angular/router';
import { Cameras } from './pages/cameras';
import { Faces } from './pages/faces';
import { Live } from './pages/live';
import { Logs } from './pages/logs';
import { StatsPage } from './pages/stats';

export const routes: Routes = [
  { path: '', component: Live, title: 'Direct · Détection temps réel' },
  { path: 'cameras', component: Cameras, title: 'Caméras · Détection temps réel' },
  { path: 'galerie', component: Faces, title: 'Galerie · Détection temps réel' },
  { path: 'logs', component: Logs, title: 'Logs · Détection temps réel' },
  { path: 'stats', component: StatsPage, title: 'Stats · Détection temps réel' },
  { path: '**', redirectTo: '' },
];
