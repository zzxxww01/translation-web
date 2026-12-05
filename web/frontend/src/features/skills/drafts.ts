/**
 * 输入框草稿：切到别的对话再切回来，没发出去的字和附件还在。
 * 文字存 localStorage（刷新页面也不丢），附件只能留在内存里（File 存不进存储）。
 * 键是对话 ID；新对话页用 NEW_RUN_DRAFT。
 */
const STORAGE_KEY = 'translation.agent.drafts';
const MAX_DRAFTS = 50;

export const NEW_RUN_DRAFT = '__new__';

const fileDrafts = new Map<string, File[]>();

function readAll(): Record<string, string> {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}') as unknown;
    return saved && typeof saved === 'object' ? (saved as Record<string, string>) : {};
  } catch {
    return {};
  }
}

export function loadDraftText(key: string): string {
  const text = readAll()[key];
  return typeof text === 'string' ? text : '';
}

export function saveDraftText(key: string, text: string): void {
  try {
    const all = readAll();
    delete all[key];
    // 新写的放最后；太多时丢最早的
    if (text) all[key] = text;
    const keys = Object.keys(all);
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_DRAFTS))) delete all[old];
    if (Object.keys(all).length) localStorage.setItem(STORAGE_KEY, JSON.stringify(all));
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // 拿不到存储时只是切走后不记得
  }
}

export function loadDraftFiles(key: string): File[] {
  return fileDrafts.get(key) ?? [];
}

export function saveDraftFiles(key: string, files: File[]): void {
  if (files.length) fileDrafts.set(key, files);
  else fileDrafts.delete(key);
}

export function clearDraft(key: string): void {
  saveDraftText(key, '');
  saveDraftFiles(key, []);
}
