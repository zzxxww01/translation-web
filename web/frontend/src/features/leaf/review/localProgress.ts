import type { Platform, Step, Usage } from './api';

type Change = { platform: Platform; step: Step; stamp: string };

// Disconnected mode has no Slack owner. Keep this tab's article checklist across reloads only.
export function localProgress(id: string, change?: Change): Usage {
  const key = 'leaf.article.progress.' + id;
  let current: Usage = {};
  try {
    const value = JSON.parse(sessionStorage.getItem(key) || '{}');
    if (value && typeof value === 'object' && !Array.isArray(value)) current = value as Usage;
  } catch { /* Read-only browsers can still copy. */ }
  if (!change) return current;
  const { step, stamp, platform } = change;
  const steps = { ...current[platform] };
  if (stamp) steps[step] = { stamp, at: Date.now() / 1000 };
  else delete steps[step];
  const next = { ...current, [platform]: steps };
  sessionStorage.setItem(key, JSON.stringify(next));
  return next;
}
