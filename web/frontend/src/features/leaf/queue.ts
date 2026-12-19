import type { Project as Article } from '@/shared/types';
import type { DraftSummary } from '../post/drafts';
import type { RunMeta } from '../skills/types';
import { states, type Board, type Project } from './api';

export type Kind = '帖子' | '文章' | '音视频' | 'Agent';
export type Stage = '待处理' | '进行中' | '需留意' | '可取用' | '已登记' | '待选取';
export type Task = {
  key: string;
  kind: Kind;
  title: string;
  info: string;
  at: number;
  stage: Stage;
  label: string;
  to: string;
  project?: string;
  group?: '视频' | '音频';
  collect?: [string, string];
};

export function projectStatus(p: Project): [Stage, string] {
  const job = p.jobs.at(-1);
  if (p.hold) return ['需留意', '暂停发布'];
  if (p.correction || p.attention) return ['需留意', p.attention?.flag || '待核实'];
  if (job && ['queued', 'tracking', 'working', 'stopping'].includes(job.state))
    return ['进行中', states[job.state]];
  if (job && ['failed', 'waiting', 'cancelled'].includes(job.state)) return ['需留意', states[job.state]];
  if (job?.stale) return ['需留意', '需更新'];
  if (Object.keys(p.publications).length) return ['已登记', '已登记'];
  if (job?.files.length && job.state === 'done') return ['可取用', '可取用'];
  return ['待处理', p.reviewed ? '已校对' : p.rows.length || !p.assets.length ? '待校对' : '待制作'];
}

export const isMedia = (r: RunMeta) => ['video-bilingual-subber', 'podcast-cn-dubber'].includes(r.skill);
export const skillTitle = (s: string) =>
  (
    ({
      'four-step-translate': '文章翻译',
      'video-bilingual-subber': '视频字幕',
      'podcast-cn-dubber': '播客制作',
      'server-dev': '研发',
    }) as Record<string, string>
  )[s] ?? '通用';
export function activeRun(r: RunMeta) {
  return !!(r.awaiting_reply || r.busy || ['running', 'waiting', 'queued', 'error'].includes(r.status));
}
export function runLabel(r: RunMeta) {
  if (r.awaiting_reply || r.status === 'waiting') return '待确认';
  if (r.status === 'error') return '出错';
  if (r.status === 'queued') return '排队中';
  return r.status === 'running' || r.busy ? '运行中' : '查看会话';
}
export function tasks(
  board: Board | undefined,
  drafts: DraftSummary[],
  articles: Article[],
  runs: RunMeta[],
): Task[] {
  const projects = Object.values(board?.projects ?? {});
  const linked = new Set(projects.flatMap((p) => p.threads.map((t) => t.join(':'))));
  const jobs = new Set(projects.flatMap((p) => p.jobs.map((j) => j.run_id)));
  const rows: Task[] = [];
  for (const p of projects) {
    const media = !!p.assets.length;
    const [stage, label] = projectStatus(p);
    const channels = Object.keys(p.publications);
    const info = [
      media ? p.assets.length + ' 份素材' : 'Slack',
      p.rows.length ? p.rows.length + ' 句双语稿' : '',
      channels.join('、'),
      p.hold ? '需核对原帖' : '',
    ]
      .filter(Boolean)
      .join(' · ');
    rows.push({
      key: 'project:' + p.id,
      project: p.id,
      title: p.title,
      kind: media ? '音视频' : '帖子',
      info,
      at: p.updated,
      stage,
      label,
      to: (media ? '/media' : '/workbench') + '?p=' + encodeURIComponent(p.id),
    });
  }
  for (const d of drafts) {
    if (d.sent_at || d.sent_auto || d.sent || (d as DraftSummary & { no_post?: boolean }).no_post) continue;
    const s = d.slack;
    if (s && linked.has(s.channel_id + ':' + s.thread_ts)) continue;
    const info = [
      s ? 'Slack' : '手动录入',
      d.versions ? d.versions + ' 版译文' : '原稿',
      d.image_count ? d.image_count + ' 张图片' : '',
    ]
      .filter(Boolean)
      .join(' · ');
    rows.push({
      key: 'post:' + d.id,
      title: d.title || d.source_preview || '未命名帖子',
      kind: '帖子',
      info,
      at: d.updated_at,
      stage: '待处理',
      label: d.versions ? '待校对' : '待翻译',
      to: s
        ? '/slack?mode=translate&tc=' + s.channel_id + '&t=' + s.thread_ts
        : '/post?draft=' + encodeURIComponent(d.id),
      collect: s ? [s.channel_id, s.thread_ts] : undefined,
    });
  }
  for (const a of articles) {
    if (a.sent_at) continue;
    rows.push({
      key: 'article:' + a.id,
      title: a.title,
      kind: '文章',
      info: '文章库' + (a.progress?.total ? ' · ' + a.progress.total + ' 段' : ''),
      at: (Date.parse(a.created_at || '') || 0) / 1000,
      stage: '待处理',
      label: '未标发送',
      to: '/articles/' + encodeURIComponent(a.id),
    });
  }
  for (const r of runs) {
    if (!activeRun(r) || jobs.has(r.id) || r.source?.startsWith('leaf:')) continue;
    const label = runLabel(r);
    rows.push({
      key: 'run:' + r.id,
      title: runTitle(r),
      kind: 'Agent',
      info: skillTitle(r.skill) + ' · ' + (r.actual_model || r.model || 'Agent'),
      at: r.updated_at,
      stage: label === '待确认' || label === '出错' ? '需留意' : '进行中',
      label,
      to: '/skills?run=' + r.id,
    });
  }
  return rows.sort(
    (a, b) =>
      Number(a.kind === 'Agent') - Number(b.kind === 'Agent') || b.at - a.at || a.key.localeCompare(b.key),
  );
}

export interface Incoming {
  channel: string;
  name: string;
  thread: string;
  target: string;
  label: string;
  kind: string;
  version: string;
  at: number;
}

export function sources(incoming: Incoming[], board?: Board): Task[] {
  const known = new Set(Object.values(board?.assets ?? {}).map((a) => JSON.stringify([a.target, a.version])));
  return incoming
    .filter((link) => !known.has(JSON.stringify([link.target, link.version])))
    .map((l) => {
      const group = l.kind === 'video' ? '视频' : '音频';
      const params = new URLSearchParams({ channel: l.channel, thread: l.thread, target: l.target });
      return {
        key: 'source:' + JSON.stringify([l.target, l.version]),
        kind: '音视频',
        title: l.label,
        group,
        info: group + ' · #' + l.name,
        at: l.at,
        stage: '待选取',
        label: '选取素材',
        to: '/media?' + params,
      };
    });
}
export const runTitle = (r: RunMeta) =>
  r.title.includes('/home/') ? skillTitle(r.skill) + '任务 · 查看会话' : r.title;
