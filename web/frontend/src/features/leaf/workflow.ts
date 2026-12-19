import { states, type Board, type Job, type Project, type Subject, type DeliveryMap } from './api';

export const stepNames = {
  review: '待审核',
  ready: '待交付',
  delivered: '已交付',
  returned: '已退回',
  draft: '未提交',
} as const;
export const filters = ['进行中', '需留意', '待审核', '待交付', '已交付'] as const;
export type Stage = (typeof filters)[number] | '待处理' | '已登记' | '待选取';

export function recordFor(subject: Subject, entries?: DeliveryMap) {
  const entry = entries?.[subject.kind + ':' + subject.item];
  const changed = !!entry && entry.version !== subject.version;
  const state: keyof typeof stepNames =
    entry && !changed ? entry.stage : subject.kind === 'job' ? 'review' : 'draft';
  return { entry, changed, state };
}

export function deliveryStatus(subject: Subject, entries?: DeliveryMap): [Stage, string] | undefined {
  const { changed, state } = recordFor(subject, entries);
  if (changed) return ['需留意', '稿件已改'];
  if (state === 'draft') return;
  if (state === 'returned') return ['需留意', '已退回'];
  return [stepNames[state], stepNames[state]];
}

export const jobSubject = (p: Project, j: Job): Subject => ({
  kind: 'job',
  item: j.id,
  version: j.id,
  project: p.id,
});
export const textSubject = (p: Project): Subject | undefined =>
  !p.assets.length && p.delivery_version && p.body?.trim()
    ? { kind: 'project', item: p.id, version: p.delivery_version }
    : undefined;
const running = new Set(['queued', 'tracking', 'working', 'stopping']);
export const jobName = (j: Job) =>
  (
    ({
      transcript: '双语翻译',
      subtitle: '视频字幕',
      short: '短视频',
      podcast: '播客配音',
      fetch: '素材取回',
      render: '成品导出',
    }) as Record<string, string>
  )[j.action] || '制作';
export function jobProgress(j: Job, board?: Board) {
  const a = board?.assets[j.asset];
  if (a?.state === 'downloading' && a.size > 0 && running.has(j.state))
    return '下载 ' + Math.min(100, Math.floor((100 * a.received) / a.size)) + '%';
  if (
    j.state === 'queued' ||
    j.state === 'waiting' ||
    j.state === 'stopping' ||
    j.state === 'failed' ||
    j.state === 'cancelled'
  )
    return states[j.state];
  return j.stage || states[j.state];
}

// A later export replaces only the same asset, action and export settings.
export function staleOutputs(p: Project) {
  const replaced = new Set<string>();
  const result: Job[] = [];
  for (const j of [...p.jobs].reverse()) {
    const key = JSON.stringify([j.asset, j.action, j.options]);
    if (j.stale && !replaced.has(key)) result.push(j);
    if (!j.stale && j.state === 'done' && j.files?.length) replaced.add(key);
  }
  return result;
}

export function projectFlow(p: Project, board?: Board) {
  const alerts: string[] = [];
  const active: string[] = [];
  const steps = new Set<Stage>();
  const deliveries: string[] = [];
  const stale = staleOutputs(p);
  if (p.hold) alerts.push('暂停发布');
  if (p.attention || p.correction) alerts.push(p.attention?.flag || '待核实');
  if (stale.length) alerts.push(stale.length + ' 版需更新');
  const subjects: Subject[] = [];
  const text = textSubject(p);
  if (text) subjects.push(text);
  for (const j of p.jobs) {
    if (running.has(j.state)) active.push(jobName(j) + ' · ' + jobProgress(j, board));
    if (['failed', 'waiting', 'cancelled'].includes(j.state) && !j.stale)
      alerts.push(jobName(j) + ' · ' + states[j.state]);
    if (j.state === 'done' && j.files?.length && !j.stale && p.assets.includes(j.asset))
      subjects.push(jobSubject(p, j));
  }
  for (const s of subjects) {
    const status = deliveryStatus(s, board?.deliveries);
    if (!status) continue;
    if (status[0] === '需留意') alerts.push(status[1]);
    else {
      steps.add(status[0]);
      deliveries.push(status[1]);
    }
  }
  if (alerts.length) steps.add('需留意');
  if (active.length) steps.add('进行中');
  if (Object.keys(p.publications).length) steps.add('已登记');
  const stage: Stage = steps.has('需留意')
    ? '需留意'
    : filters.find((v) => steps.has(v)) || (steps.has('已登记') ? '已登记' : '待处理');
  const label =
    alerts[0] ||
    (active.length
      ? '制作中'
      : stage === '待处理'
        ? p.reviewed
          ? '已校对'
          : p.rows.length || !p.assets.length
            ? '待校对'
            : '待制作'
        : stage);
  const summary = [
    ...active,
    ...alerts.slice(1),
    ...[...new Set(deliveries)].map((v) => v + ' ' + deliveries.filter((x) => x === v).length),
  ].join(' · ');
  return { stage, label, steps: Array.from(steps), summary, stale };
}
