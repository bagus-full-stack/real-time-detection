import { HttpClient, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { catchError, throwError } from 'rxjs';

export interface Status {
  running: boolean;
  message: string;
  stats: Record<string, number>;
  people: Record<string, string>;
  settings: {
    tracking: boolean; face_rec: boolean; model: string; deepface: boolean;
    blur_captures: boolean; zone: number[] | null;
    face_model: string; face_models: string[]; face_threshold: number; anti_spoofing: boolean; keep_unknowns: boolean;
  };
  retention_days: number;
  models: string[];
}
export interface LogRow { Date: string; Heure: string; Nom: string; Details: string; Image_Preuve: string }
export interface Stats { total: number; by_hour: number[]; by_day: Record<string, number>; by_name: Record<string, number> }
export interface Presence { date: string; nom: string; arrivee: string; depart: string }
export type SettingsPatch = Partial<{
  tracking: boolean; face_rec: boolean; model: string; blur_captures: boolean;
  face_model: string; face_threshold: number; anti_spoofing: boolean; keep_unknowns: boolean;
}>;

/** Ajoute la clé API et la caméra choisie ("" = navigateur) à chaque appel. */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const api = inject(ApiService);
  let r = req;
  if (api.key()) r = r.clone({ setHeaders: { 'X-API-Key': api.key() } });
  if (api.cam()) r = r.clone({ params: r.params.set('cam', api.cam()) });
  return next(r).pipe(
    catchError((e) => {
      if (e.status === 403 && api.key()) api.logout(); // clé refusée : on redemande
      return throwError(() => e);
    }),
  );
};

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);
  key = signal(sessionStorage.getItem('api_key') ?? '');
  cam = signal(''); // "" = caméra du navigateur, sinon nom d'une caméra IP configurée côté serveur

  setKey(k: string) { sessionStorage.setItem('api_key', k); this.key.set(k); }
  logout() {
    sessionStorage.clear();
    this.key.set('');
    this.cam.set('');
  }

  frame(jpeg: Blob) { return this.http.post('/api/frame', jpeg, { responseType: 'blob' }); }
  cameraFrame() { return this.http.get('/api/camera/frame', { responseType: 'blob' }); }
  cameras() { return this.http.get<string[]>('/api/cameras'); }
  status() { return this.http.get<Status>('/api/status'); }
  start(consent: boolean) { return this.http.post<Status>('/api/camera/start', { consent }); }
  stop() { return this.http.post<Status>('/api/camera/stop', {}); }
  settings(s: SettingsPatch) { return this.http.put<Status>('/api/settings', s); }
  setZone(zone: number[] | null) { return this.http.put<Status>('/api/zone', { zone }); }
  setRetention(days: number) { return this.http.put<{ retention_days: number }>('/api/retention', { days }); }
  stats() { return this.http.get<Stats>('/api/stats'); }
  presence() { return this.http.get<Presence[]>('/api/presence'); }
  watchlist() { return this.http.get<string[]>('/api/watchlist'); }
  setWatch(name: string, watch: boolean) { return this.http.put<string[]>(`/api/faces/${encodeURIComponent(name)}/watch`, { watch }); }
  unknowns() { return this.http.get<string[]>('/api/unknowns'); }
  unknownImage(f: string) { return this.http.get(`/api/unknowns/${encodeURIComponent(f)}/image`, { responseType: 'blob' }); }
  nameUnknown(f: string, name: string) { return this.http.post(`/api/unknowns/${encodeURIComponent(f)}/name`, { name }); }
  deleteUnknown(f: string) { return this.http.delete(`/api/unknowns/${encodeURIComponent(f)}`); }
  faces() { return this.http.get<string[]>('/api/faces'); }
  faceImage(name: string) { return this.http.get(`/api/faces/${encodeURIComponent(name)}/image`, { responseType: 'blob' }); }
  exportFace(name: string) { return this.http.get(`/api/faces/${encodeURIComponent(name)}/export`, { responseType: 'blob' }); }
  capture(name: string) { return this.http.post('/api/faces/capture', { name }); }
  rename(name: string, to: string) { return this.http.patch(`/api/faces/${encodeURIComponent(name)}`, { name: to }); }
  remove(name: string) { return this.http.delete(`/api/faces/${encodeURIComponent(name)}`); }
  logs(limit: number, offset: number) {
    return this.http.get<{ total: number; items: LogRow[] }>('/api/logs', { params: { limit, offset } });
  }
  captureImage(file: string) { return this.http.get(`/api/logs/captures/${encodeURIComponent(file)}`, { responseType: 'blob' }); }
}
