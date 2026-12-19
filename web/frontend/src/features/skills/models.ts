import type { Harness } from './harness';
import { renameStorageKey } from '@/shared/storageKeys';

const STORAGE_KEY = 'translation.agent.concrete-model';
renameStorageKey('momo.agent.concrete-model', STORAGE_KEY);

export function loadModel(agent: string, harness: Harness): string {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}')[`${agent}:${harness}`];
    if (harness === 'codex' && typeof value === 'string' && /^(?:anthropic\/)?(?:claude|opus|sonnet|haiku)\b/i.test(value.trim())) return '';
    return typeof value === 'string' ? value : '';
  } catch {
    return '';
  }
}

export function saveModel(agent: string, harness: Harness, model: string): void {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}');
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...saved, [`${agent}:${harness}`]: model }));
  } catch {
    // Local storage is optional; the server still stores the choice on the run.
  }
}
