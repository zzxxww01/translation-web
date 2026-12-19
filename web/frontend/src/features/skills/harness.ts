import { renameStorageKey } from '@/shared/storageKeys';

/** 服务器上执行任务的运行工具；具体模型单独选择。 */
export type Harness = 'claude' | 'codex' | 'antigravity';

export const HARNESSES: { id: Harness; label: string; note: string }[] = [
  { id: 'codex', label: 'Codex', note: '用你的 ChatGPT 订阅（Codex）' },
  { id: 'claude', label: 'Claude', note: '仅本次使用 Claude，下次默认 Codex' },
  // 内部 id 仍是 antigravity（服务器上的 agy CLI），界面上叫 Gemini
  { id: 'antigravity', label: 'Gemini', note: '用服务器上登录的 Google 账号（Gemini）' },
];

export function harnessLabel(harness: string | undefined): string {
  return HARNESSES.find(item => item.id === harness)?.label ?? 'Claude';
}

const STORAGE_KEY = 'translation.agent.model';
renameStorageKey('momo.agent.model', STORAGE_KEY);

// Claude 仅供本次手选。旧标签页可能在迁移后再次写入 Claude，读取时始终检查。
function preferences(): Record<string, string> {
  const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}');
  if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return {};
  let changed = false;
  for (const name of Object.keys(saved)) {
    if (saved[name] === 'claude') {
      saved[name] = 'codex';
      changed = true;
    }
  }
  if (changed) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(saved)); } catch { /* 只读存储也使用修正值 */ }
  }
  return saved;
}

export function loadHarness(agent: string, fallback: Harness): Harness {
  const defaultHarness = fallback === 'claude' ? 'codex' : fallback;
  try {
    const saved = preferences()[agent];
    return saved === 'codex' || saved === 'antigravity' ? saved : defaultHarness;
  } catch {
    return defaultHarness;
  }
}

export function saveHarness(agent: string, harness: Harness): void {
  try {
    const saved = preferences();
    const next = harness === 'claude' ? 'codex' : harness;
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...saved, [agent]: next }));
  } catch {
    // 拿不到存储时只是下次不记得
  }
}
