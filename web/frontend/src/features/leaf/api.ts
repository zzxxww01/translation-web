import { apiClient } from '@/shared/api/client';
import { loadHarness, harnessLabel } from '../skills/harness';
import { loadModel } from '../skills/models';

export type Cue = { start: number; end: number; speaker: string; en: string; zh: string; screen: string };
export type Asset = {
  id: string;
  kind: string;
  label: string;
  target: string;
  version: string;
  size: number;
  received: number;
  file_id?: string;
  state: string;
  duration: number;
  width: number;
  height: number;
  wave?: number[];
  audio: boolean;
  speech?: string;
};
export type Job = {
  id: string;
  stage: string;
  asset: string;
  state: string;
  action: string;
  run_id: string;
  rev: number;
  files: string[];
  sample?: string;
  error: string;
  stale?: boolean;
  harness: string;
  finished: number;
  options: { start?: number; end?: number; title?: string; body?: string };
};
type Note = { author: string; ts: string; text: string; files: string[]; link: string; flag: string };
export type Project = {
  delivery_version?: string;
  id: string;
  title: string;
  primary: string;
  clock: string;
  rev: number;
  rows: Cue[];
  assets: string[];
  jobs: Job[];
  threads: [string, string][];
  body: string;
  skip: string[];
  mode: string;
  reviewed: boolean;
  updated: number;
  alignment: Record<
    string,
    { offset: number | null; points?: { at: number; offset: number | null; score: number }[] }
  >;
  hold?: Note;
  attention?: Note;
  discussion: Note[];
  correction: boolean;
  history: { rev?: number }[];
  publications: Record<string, { at: number; version: string; url: string }>;
};
export type DeliveryStage = 'review' | 'ready' | 'returned' | 'delivered';
export type DeliveryEvent = {
  stage: DeliveryStage;
  at: number;
  action: string;
  note: string;
  version: string;
};
export type RecordEntry = DeliveryEvent & {
  title: string;
  kind: Subject['kind'];
  seq: number;
  events: DeliveryEvent[];
};
export type DeliveryMap = Record<string, RecordEntry>;
export type Subject = {
  kind: 'article' | 'post' | 'project' | 'job';
  item: string;
  version: string;
  project?: string;
};
export type Board = {
  deliveries?: DeliveryMap;
  translations?: Record<string, string>;
  projects: Record<string, Project>;
  assets: Record<string, Asset>;
};
export const list = () => apiClient.get<Board>('/leaf', { retry: false });
export const change = (body: object) =>
  apiClient.post<{ project: string; job?: string }>('/leaf', body, { retry: false, timeout: 60000 });
export function tool(action: string) {
  const skill = action === 'podcast' ? 'podcast-cn-dubber' : 'video-bilingual-subber';
  const harness = loadHarness(skill, 'codex');
  return { harness, model: loadModel(skill, harness) };
}
export const toolName = (action: string) => harnessLabel(tool(action).harness);
export const states: Record<string, string> = {
  queued: '排队中',
  working: '处理中',
  waiting: '等你确认',
  tracking: '进行中',
  stopping: '正在取消',
  cancelled: '已取消',
  failed: '失败',
  done: '已完成',
};
export const notice = '所选内容将交给所选 Agent，字幕转写使用 Google Gemini，播客语音处理使用阿里云百炼。';
export const address = (p: Project, j: Job, name: string) =>
  '/api/leaf/exports/' + p.id + '/' + j.id + '/' + encodeURIComponent(name);
export const clock = (v: number) => Math.floor(v / 60) + ':' + String(Math.floor(v % 60)).padStart(2, '0');
