import { HttpClient, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';

const KEY = 'api_key';

export interface Status {
  running: boolean;
  message: string;
  stats: Record<string, number>;
  people: Record<string, string>;
  settings: { tracking: boolean; face_rec: boolean; hd: boolean; model: string; deepface: boolean };
  retention_days: number;
  models: string[];
}
export interface LogRow { Date: string; Heure: string; Nom: string; Details: string; Image_Preuve: string }

/** Ajoute X-API-Key (clé simple, comme FasoConnect : pas de JWT). */
export const apiKeyInterceptor: HttpInterceptorFn = (req, next) => {
  const key = inject(ApiService).key();
  return next(key ? req.clone({ setHeaders: { 'X-API-Key': key } }) : req);
};

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);
  key = signal(localStorage.getItem(KEY) ?? '');

  setKey(k: string) { localStorage.setItem(KEY, k); this.key.set(k); }
  streamUrl() { return `/api/stream?key=${encodeURIComponent(this.key())}&t=${Date.now()}`; }

  status() { return this.http.get<Status>('/api/status'); }
  start(consent: boolean) { return this.http.post<Status>('/api/camera/start', { consent }); }
  stop() { return this.http.post<Status>('/api/camera/stop', {}); }
  settings(s: Partial<{ tracking: boolean; face_rec: boolean; hd: boolean; model: string }>) {
    return this.http.put<Status>('/api/settings', s);
  }
  faces() { return this.http.get<string[]>('/api/faces'); }
  faceImage(name: string) { return this.http.get(`/api/faces/${encodeURIComponent(name)}/image`, { responseType: 'blob' }); }
  capture(name: string) { return this.http.post('/api/faces/capture', { name }); }
  rename(name: string, to: string) { return this.http.patch(`/api/faces/${encodeURIComponent(name)}`, { name: to }); }
  remove(name: string) { return this.http.delete(`/api/faces/${encodeURIComponent(name)}`); }
  logs(limit: number, offset: number) {
    return this.http.get<{ total: number; items: LogRow[] }>('/api/logs', { params: { limit, offset } });
  }
  captureImage(file: string) { return this.http.get(`/api/logs/captures/${encodeURIComponent(file)}`, { responseType: 'blob' }); }
}
