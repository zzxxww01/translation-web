import { apiClient, ApiErrorWrapper } from '../../shared/api/client';
import type { Agent, Answers, ModelCatalog, RunFile, RunMeta, RuntimeUpdateSnapshot, SkillFiles, SlashCommand } from './types';
import type { Harness } from './harness';

export const SKILLS_BASE = '/api/skills';

export const skillsApi = {
  me: () => apiClient.get<{ ok: boolean; max_active: number; max_upload_mb: number }>('/skills/me', { retry: false }),
  login: (password: string) => apiClient.post<{ ok: boolean }>('/skills/login', { password }, { retry: false }),
  logout: () => apiClient.post('/skills/logout'),
  // 旧版服务端只给 name/description/available，用 normalizeCatalog 补齐
  catalog: () => apiClient.get<Partial<Agent>[]>('/skills/catalog'),
  skillFiles: (name: string) => apiClient.get<SkillFiles>(`/skills/catalog/${encodeURIComponent(name)}/files`, { retry: false }),
  skillFile: (name: string, path: string) => apiClient.get<{ path: string; content: string }>(
    `/skills/catalog/${encodeURIComponent(name)}/files/${path.split('/').map(encodeURIComponent).join('/')}`, { retry: false }),
  models: (harness: Harness, refresh = false) => apiClient.get<ModelCatalog>(`/skills/models/${harness}`, {
    retry: false, ...(refresh ? { params: { refresh: true } } : {}),
  }),
  commands: (harness: Harness) => apiClient.get<{ commands: SlashCommand[] }>(`/skills/commands/${harness}`, { retry: false }),
  runtimeStatus: () => apiClient.get<RuntimeUpdateSnapshot>('/skills/runtime', { retry: false }),
  checkUpdates: () => apiClient.post<RuntimeUpdateSnapshot>('/skills/runtime/check', undefined, { retry: false, timeout: 90_000 }),
  updateRuntime: (harness: Harness) => apiClient.post<RuntimeUpdateSnapshot>(`/skills/runtime/${harness}/update`, undefined, { retry: false }),
  runs: () => apiClient.get<RunMeta[]>('/skills/runs'),
  runBySource: (source: string) =>
    // 旧版服务端不认 source 参数会返回全部对话，所以这里再按 source 筛一遍
    apiClient.get<RunMeta[]>('/skills/runs', { params: { source }, retry: false })
      .then(list => list.find(run => run.source === source) ?? null),
  files: (runId: string) => apiClient.get<RunFile[]>(`/skills/runs/${runId}/files`),
  answer: (runId: string, qid: string, payload: { answers?: Answers; response?: string }) =>
    apiClient.post<RunMeta>(`/skills/runs/${runId}/answer`, { qid, ...payload }, { retry: false }),
  interrupt: (runId: string) => apiClient.post<RunMeta>(`/skills/runs/${runId}/interrupt`, undefined, { retry: false }),
  stop: (runId: string) => apiClient.post<RunMeta>(`/skills/runs/${runId}/stop`, undefined, { retry: false, timeout: 90_000 }),
  remove: async (runId: string) => {
    const result = await apiClient.delete<{ ok: boolean }>(`/skills/runs/${runId}`);
    window.dispatchEvent(new CustomEvent('agent-removed', { detail: runId }));
    return result;
  },
  pin: (runId: string, pinned: boolean) => apiClient.put<RunMeta>(`/skills/runs/${runId}/pin`, { pinned }, { retry: false }),
  /** 叉掉「等你确认」：这一轮不用确认，也不自动按建议继续 */
  dismissAwaiting: (runId: string) =>
    apiClient.post<RunMeta>(`/skills/runs/${runId}/dismiss-awaiting`, undefined, { retry: false }),
  editHeld: (runId: string, hid: string, text: string) =>
    apiClient.put<RunMeta>(`/skills/runs/${runId}/held/${hid}`, { text }, { retry: false }),
  deleteHeld: (runId: string, hid: string) => apiClient.delete<RunMeta>(`/skills/runs/${runId}/held/${hid}`),
  sendHeld: (runId: string, hid: string) =>
    apiClient.post<RunMeta>(`/skills/runs/${runId}/held/${hid}/send`, undefined, { retry: false }),
};

export function fileUrl(runId: string, path: string): string {
  return `${SKILLS_BASE}/runs/${runId}/files/${path.split('/').map(encodeURIComponent).join('/')}`;
}

export function eventsUrl(runId: string, after: number): string {
  return `${SKILLS_BASE}/runs/${runId}/events?after=${after}`;
}

/** multipart 提交，带上传进度。fetch 拿不到上传进度，所以用 XHR。 */
function postMultipart<T>(path: string, form: FormData, onProgress?: (percent: number) => void): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${SKILLS_BASE}${path}`);
    xhr.timeout = 0; // 大文件上传时间不可预估；首条消息的起进程时间由服务器自己兜底
    xhr.upload.addEventListener('progress', event => {
      if (event.lengthComputable && event.total > 0) onProgress?.(Math.round((event.loaded / event.total) * 100));
    });
    xhr.addEventListener('load', () => {
      let data: unknown;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        data = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data as T);
        return;
      }
      const detail = (data as { detail?: unknown } | undefined)?.detail;
      reject(new ApiErrorWrapper(typeof detail === 'string' ? detail : `请求失败（${xhr.status}）`, xhr.status, data));
    });
    xhr.addEventListener('error', () => reject(new ApiErrorWrapper('网络错误，请重试')));
    xhr.send(form);
  });
}

/** 需要你确认（比如术语表）时，多少分钟没回复就让它按自己的建议继续；和网页版术语确认的 10 分钟一致 */
export const AUTO_REPLY_MINUTES = 10;

export function startRun(
  input: {
    skill: string; message: string; files: File[]; harness?: Harness; model?: string; autoReplyMinutes?: number; title?: string;
    /** 翻译服务 Slack 页给会话 / thread 配 agent 时传；同一个 source 服务端只建一个对话 */
    source?: string;
  },
  onProgress?: (percent: number) => void
): Promise<RunMeta> {
  const form = new FormData();
  form.append('skill', input.skill);
  form.append('harness', input.harness ?? 'codex');
  if (input.model) form.append('model', input.model);
  form.append('message', input.message);
  if (input.autoReplyMinutes) form.append('auto_reply_minutes', String(input.autoReplyMinutes));
  if (input.title) form.append('title', input.title);
  if (input.source) form.append('source', input.source);
  input.files.forEach(file => form.append('files', file));
  return postMultipart<RunMeta>('/runs', form, onProgress);
}

export function sendMessage(
  runId: string,
  input: { message: string; files: File[]; /** queue：agent 在干活时先挂起，这一轮结束再发 */ mode?: 'now' | 'queue' },
  onProgress?: (percent: number) => void
): Promise<RunMeta> {
  const form = new FormData();
  form.append('message', input.message);
  if (input.mode) form.append('mode', input.mode);
  input.files.forEach(file => form.append('files', file));
  return postMultipart<RunMeta>(`/runs/${runId}/messages`, form, onProgress);
}
