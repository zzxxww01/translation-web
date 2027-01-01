import type { ArchiveKind, Delivery, Followup, Layout, MonthlySummary, Output, Platform, ReviewBoard, ReviewSummary, Step, Supplement, Usage } from './api';
import { groupOf, kindOf, matches, taskType, workNames, type WorkFilter } from './taskGroups';

export const lanes = {
  attention: '今天需跟进', resume: '继续上次取用', ready: '可直接审核', receipt: '已有回图',
  waiting: '等待素材或制作', info: '内部提醒', taken: '已取用，仍可复制', parked: '已收起',
  translated: '新补译 · 可审核', archive: '历史未确认', shelf: '本机留存长文',
  restored: '已发长文 · 修复副本', supplement: '已发长文 · 补译与补图', library: '往期文章', handled: '本人确认已处理',
};
type Lane = keyof typeof lanes;
const fullDate = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric', day: 'numeric' });
export const archiveDate = (ts: number) => ts > 0 ? fullDate.format(ts * 1000) : '';
const yearOnly = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', year: 'numeric' });
export const archiveYear = (ts: number) => ts > 0 ? yearOnly.format(ts * 1000) : '';
export const platforms: Record<Platform, string> = { xhs: '小红书', wechat: '公众号', other: '其他平台', slack: 'Slack' };
export const labels: Record<Step, string> = {
  title: '标题', body: '正文', media: '素材', reply: '回复', published: '已发', later: '暂缓', view: '查看',
};
export interface Row {
  id: string;
  kind: Exclude<WorkFilter, 'any' | 'handled'>;
  title: string;
  tag: string;
  action: string;
  source: string;
  date: number;
  direct: boolean;
  lane: Lane;
  platform: Platform;
  usage: NonNullable<Usage[Platform]>;
  steps: Partial<Record<Step, string>>;
  pending: Step[];
  changed: Step[];
  post?: ReviewSummary;
  note?: Followup;
  report?: MonthlySummary;
  related?: Followup;
  meta?: Delivery;
  layout?: Layout;
  output?: Output;
  supplement?: Supplement;
  addendum?: Supplement;
  history?: boolean;
}

function latestPlatform(usage: Usage = {}) {
  return (Object.keys(usage) as Platform[]).filter(p => p !== 'slack')
    .map(p => ({ p, at: Math.max(0, ...Object.values(usage[p] ?? {}).map(s => s.at)) }))
    .filter(x => x.at).sort((a, b) => b.at - a.at)[0]?.p;
}

type Input = Omit<Row, 'usage' | 'pending' | 'changed'>;
const isArchive = (r: Row) => r.history || ['archive', 'parked', 'handled', 'supplement'].includes(r.lane);
function decorate(input: Input, all?: Usage): Row {
  const usage = all?.[input.platform] ?? {};
  const keys = Object.keys(input.steps) as Step[];
  const pending = keys.filter(k => usage[k]?.stamp !== input.steps[k]);
  const changed = pending.filter(k => usage[k]);
  const touched = keys.some(k => usage[k]);
  const row = { ...input, usage, pending, changed };
  if (usage.published || row.note?.state === 'done' || row.report?.status === 'sent') row.lane = 'handled';
  else if (usage.later || row.post?.state === 'ignored') row.lane = 'parked';
  else if (row.history) {
    const kind = row.note?.archiveKind;
    row.lane = kind && kind !== 'saved' ? kind : row.id.startsWith('archive-') ? 'shelf' : 'archive';
  }
  else if (row.lane !== 'waiting' && !row.report) {
    if (keys.length && !pending.length) row.lane = 'taken';
    else if (touched) row.lane = 'resume';
    else if (input.post?.state === 'done' && !all) row.lane = 'taken';
    else if (row.meta?.screens?.length) row.lane = 'receipt';
  }
  if (row.lane === 'resume') row.action = changed.length ? '更新了' + changed.map(s => labels[s]).join('、')
    : '还差' + pending.map(s => labels[s]).join('、');
  if (row.lane === 'taken') row.action = '可再次复制';
  if (row.lane === 'receipt') row.action = '看回图或再取用';
  if (row.lane === 'handled') row.action = usage.published ? '已标记发布' : '已处理';
  return row;
}

export function buildRows(board: ReviewBoard, destinations: Record<string, Platform> = {}): Row[] {
  const ws = board.workspace!;
  const notes = [...(board.followups ?? []), ...ws.articles];
  const linked = new Set<string>();
  const rows = board.items.map(post => {
    const kind = kindOf(post);
    const media = kind === 'media';
    const related = media ? notes.find(f => f.kind === 'media' && f.reviewId === post.id && f.state !== 'done') : undefined;
    if (related) linked.add(related.id);
    const output = related?.production?.find(o => o.kind === 'subtitle' || o.kind === 'transcript');
    const meta = ws.posts[post.id];
    const group = groupOf(post);
    const internal = taskType(post) === '内部提醒';
    const ready = group === 'ready' || group === 'done';
    const platform = destinations[post.id] ?? latestPlatform(ws.usage[post.id]) ??
      (post.platform === '微信' ? 'wechat' : internal ? 'slack' : 'xhs');
    const steps: Row['steps'] = {};
    if (!internal) {
      if (meta?.pack) steps.media = meta.pack.sha;
      else if (media && (output || !post.historyOnly))
        steps.media = output ? [output.key, output.job, meta?.mediaStamp].join(':') : meta?.mediaStamp || post.version;
      else if (meta?.imageCount) steps.media = meta.mediaStamp || post.version;
      if (post.title) steps.title = meta?.titleStamp || post.version;
      steps.body = meta?.bodyStamp || post.version;
    }
    const missing = media && !meta?.pack && (!output ? !post.historyOnly : output.state !== 'ready');
    const packed = meta?.pack?.kind === 'pictures' ?
      (meta.pack.sets && meta.pack.sets.length > 1 ? meta.pack.sets.length + ' 条配文 · ' : '') + meta.pack.count + ' 张配图'
      : meta?.pack ? (meta.pack.sets?.length || 1) + ' 条配文 · ' +
        (meta.pack.readyClips ? meta.pack.readyClips + ' 个成片' : meta.pack.count + ' 份字幕') : '';
    const paused = ['working', 'paused'].includes(group);
    const lane = internal ? 'info' : paused || missing ? 'waiting' : !ready || post.direct ? 'attention' : 'ready';
    const action = internal ? '查看名单' : group === 'paused' ? '待补齐原稿或素材' : group === 'working' ? '正在准备译稿'
      : !ready ? '核对版本' : missing ? '等待字幕成片' : packed || (media ? output ? '取成片和配文' : '取视频配文'
        : meta?.imageCount ? meta.imageCount + ' 张配图' : '取标题和正文');
    return decorate({
      id: post.id, kind, title: post.title, post, meta, related, output, history: post.historyOnly, lane,
      tag: taskType(post), action, source: post.who, date: post.postedAt || post.updated,
      direct: !!post.direct, platform, steps,
    }, ws.usage[post.id]);
  });

  const pairs = new Map<string, Followup>();
  for (const dm of notes) {
    if (dm.kind !== 'dm' || !dm.linkedId || dm.state === 'done' || linked.has(dm.linkedId)) continue;
    const channel = notes.find(n => n.id === dm.linkedId && n.kind === 'channel' && n.state !== 'done');
    if (channel) {
      pairs.set(dm.id, channel);
      linked.add(channel.id);
    }
  }
  for (const note of notes) {
    if (linked.has(note.id)) continue;
    const related = pairs.get(note.id);
    const id = note.id;
    const kind = note.kind === 'asset' ? 'other' : note.kind;
    const output = note.production?.find(o => o.kind !== 'reply');
    const article = kind === 'article';
    const media = kind === 'media';
    const layout = article && output?.project ? ws.layouts?.[output.project] : undefined;
    const waiting = note.state === 'waiting' || (output && output.state !== 'ready') || (layout && layout.state !== 'ready');
    const reply = kind === 'dm' || kind === 'channel';
    const direct = !!note.direct || !!related?.direct;
    const tag = related ? '私信 + 频道' : article ? output?.label.includes('节选') ? '长文节选' : '公众号长文'
      : media ? '音视频' : workNames[kind];
    const told = note.acknowledgedAt ? '已回应，核对进度' : '';
    const muted = note.state === 'done';
    const source = note.author;
    const title = related ? source.split(' ')[0] + ' 催办 · ' + related.title
      : reply && ['回复 Slack 讨论', '回复私信'].includes(note.title) ? source + ' · ' + note.note.slice(0, 64)
      : layout?.heading || note.title;
    const steps: Row['steps'] = {};
    if (article && output) {
      steps.title = layout?.titleStamp || output.key;
      steps.body = layout?.bodyStamp || output.key;
    } else if (media && output) steps.media = [output.key, output.job].join(':');
    else if (note.draft) steps.reply = note.version;
    const lane = waiting ? 'waiting' : reply || direct || muted ? 'attention' : 'ready';
    const action = waiting ? note.state === 'waiting' ? '等对方补充素材' : layout?.state === 'blocked' ? '检查排版' : '正在准备'
      : article ? '审核图文' + (layout?.imageCount ? ' · ' + layout.imageCount + ' 张图' : '') : media ? '审核字幕'
      : told || (note.draft ? '审核回复' : '看原讨论');
    const platform = article ? 'wechat' : media && output ? 'xhs' : 'slack';
    const row = decorate({ id, kind, tag, title, action, source, date: note.postedAt, direct, note, related,
      history: note.historyOnly, output, layout, lane, platform, steps }, ws.usage[id]);
    if (related && !isArchive(row)) {
      const dmTaken = !!note.draft && row.usage.reply?.stamp === note.version;
      const roomTaken = !!related.draft && ws.usage[related.id]?.slack?.reply?.stamp === related.version;
      if (dmTaken !== roomTaken) {
        row.lane = 'resume';
        row.action = dmTaken ? '还差频道回复' : '还差私信回复';
      }
    }
    rows.push(row);
  }
  if (board.monthly) {
    const report = board.monthly;
    const id = 'month-' + report.period;
    const action = report.missing.length ? '还差 ' + report.missing.length + ' 项数据' : '复制英文月报';
    rows.push(decorate({ id, kind: 'report', title: Number(report.period.slice(5)) + ' 月社媒月报',
      tag: '月报', action, source: 'Michelle Shen', date: Date.parse(report.due) / 1000, direct: false,
      lane: report.status === 'preparing' ? 'waiting' : 'attention', platform: 'slack', steps: {}, report }, ws.usage[id]));
  }
  for (const patch of ws.supplements ?? []) {
    const restored = rows.find(r => r.note?.archiveKind === 'restored' && r.note.sentProject === patch.project);
    if (restored) {
      restored.addendum = patch;
      continue;
    }
    const n = patch.galleries?.reduce((sum, g) => sum + Math.max(0, g.figures.length - 1), 0) || 0;
    const action = [patch.patches.length && patch.patches.length + ' 处补译', n && n + ' 张补图'].filter(Boolean).join(' · ');
    rows.push({ id: 'patch-' + patch.version, kind: 'article', title: patch.title, tag: n ? '已发稿补图' : '已发稿补译',
      action, source: 'SemiAnalysis', date: 0, direct: false, lane: 'supplement',
      platform: 'wechat', usage: {}, steps: {}, pending: [], changed: [], supplement: patch, history: true });
  }
  const rank = (r: Row) => r.report ? 0 : r.lane === 'resume' ? 1 : r.direct && !r.note?.acknowledgedAt ? 2 :
    r.kind === 'dm' || r.kind === 'channel' ? 3 : 4;
  const lanesInOrder = Object.keys(lanes) as Lane[];
  return rows.sort((a, b) => lanesInOrder.indexOf(a.lane) - lanesInOrder.indexOf(b.lane)
    || rank(a) - rank(b) || b.date - a.date);
}

export function filterRows(rows: Row[], opts: {
  collection?: 'social'; year?: string;
  category?: string; query?: string; direct?: boolean; kind?: WorkFilter; edition?: ArchiveKind;
}) {
  const query = opts.query?.trim().toLowerCase();
  return rows.filter(r => {
    if (opts.kind === 'handled') return ['taken', 'handled', 'parked'].includes(r.lane);
    if (opts.kind && opts.kind !== 'any' && r.kind !== opts.kind && r.related?.kind !== opts.kind) return false;
    if (opts.direct && !r.direct) return false;
    if (opts.category === 'history' && !isArchive(r)) return false;
    if (opts.category === 'history' && opts.collection && r.meta?.collection !== opts.collection) return false;
    if (opts.category === 'history' && opts.kind === 'article' && opts.edition) {
      const edition = r.supplement ? 'restored' : r.note?.archiveKind ?? 'saved';
      if (edition !== opts.edition) return false;
      if (edition === 'library' && opts.year && archiveYear(r.date) !== opts.year) return false;
    }
    if (opts.category === 'done' && !['taken', 'handled'].includes(r.lane)) return false;
    if (opts.category && !['mine', 'all', 'done', 'history'].includes(opts.category) &&
        (!r.post || groupOf(r.post) !== opts.category)) return false;
    if (query) return (r.post && matches(r.post, query)) ||
      [r.title, r.source, r.action, r.tag, r.meta?.original, ...(r.meta?.aliases ?? []), r.post?.excerpt,
        r.note?.note, r.note?.originalTitle, r.note?.title, r.note?.draft, r.related?.author, r.related?.title,
        r.related?.note, r.layout?.original, r.addendum?.title].join(' ').toLowerCase().includes(query);
    return !isArchive(r) || (!!opts.category && opts.category !== 'mine');
  });
}

export function separateTitle(html: string) {
  const template = document.createElement('template');
  template.innerHTML = html;
  const first = template.content.firstElementChild;
  const heading = first?.tagName === 'SECTION' ? first.firstElementChild : first;
  if (!heading || heading.tagName !== 'H1' || heading.querySelector('img,[data-latex]')) return { title: '', body: html };
  const title = heading.textContent?.trim() ?? '';
  if (!title) return { title: '', body: html };
  heading.remove();
  return { title, body: template.innerHTML };
}
