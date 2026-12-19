import type { Asset, Project } from './api';
import type { Incoming } from './queue';
const normalize = (v: string) => v.normalize('NFKC').trim().toLowerCase();
const stem = (v: string) => normalize(v).replace(/\.[a-z0-9]{1,6}$/, '');
export function searchFiles(items: Incoming[], query: string) {
  const q = normalize(query);
  return q ? items.filter((f) => normalize(f.label + ' ' + f.name + ' ' + f.target).includes(q)) : [];
}
export function connections(
  item: Asset,
  projects: Project[],
  assets: Record<string, Asset>,
  channel: string,
  thread: string,
) {
  return projects
    .flatMap((p) => {
      const attached = p.assets.map((id) => assets[id]).filter(Boolean);
      const exact = attached.some((a) => a.target === item.target && a.version === item.version);
      const earlier = attached.some((a) => a.target === item.target);
      const sameThread = p.threads.some(([c, t]) => c === channel && t === thread);
      const sameName =
        item.file_id &&
        (stem(p.title) === stem(item.label) || attached.some((a) => stem(a.label) === stem(item.label)));
      const reason = exact
        ? '已关联'
        : earlier
          ? '同一素材的其他版本'
          : sameName
            ? '同名候选'
            : sameThread
              ? '同一讨论'
              : '';
      return reason ? [{ p, exact, reason }] : [];
    })
    .sort((a, b) => Number(b.exact) - Number(a.exact));
}
