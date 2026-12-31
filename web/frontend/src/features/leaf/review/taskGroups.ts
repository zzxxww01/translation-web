import type { Followup, ReviewSummary as Task } from './api';

export const groups = ['check', 'compare', 'ready', 'retry', 'working', 'paused', 'done', 'ignored'] as const;
export type Group = (typeof groups)[number];
export const titles: Record<Group, string> = {
  ready: '审核并复制',
  compare: '选择版本',
  check: '需要你决定',
  retry: '处理异常',
  working: 'AI 处理中',
  paused: '暂缓处理',
  done: '已复制',
  ignored: '已收起',
};

export function groupOf(t: Task): Group {
  if (t.state === 'ignored') return 'ignored';
  if (t.blocked) return 'paused';
  if (t.state === 'done') return 'done';
  if (t.completeOnly && t.missingFiles) return 'paused';
  if (t.state === 'working' || t.revising || t.proof?.status === 'pending') return 'working';
  if (t.failed || !t.chars || t.revisionError || t.proof?.status === 'error') return 'retry';
  if (t.hasRevision || t.hasSuggestion) return 'compare';
  if (t.proof?.status === 'decision') return 'check';
  return t.state;
}

const actionableGroup = (group: Group) => ['ready', 'check', 'compare'].includes(group);
export const actionable = (t: Task) => actionableGroup(groupOf(t));
export const taskType = (row: Task) => row.taskType?.trim() || row.kind.trim() || '其他';

// The source (channel, DM, mention) is independent of the text to be reviewed.
type Work = { family: string; action: string; use: string };
const work: Record<string, Work> = {
  内部提醒: { family: '内部跟进', action: '核对内部名单', use: '核对名单是否涉及你，如需回复请回到 Slack 原讨论。' },
  图文帖: { family: '帖子翻译', action: '审核图文帖', use: '复制中文帖文，搭配原帖图片使用。' },
  文字帖: { family: '帖子翻译', action: '审核文字帖', use: '复制中文帖文，是否发布由你决定。' },
  帖子: { family: '帖子翻译', action: '审核帖子译文', use: '复制中文帖文，是否发布由你决定。' },
  转发配文: { family: '帖子翻译', action: '审核转发配文', use: '引用原帖时，复制这段中文配文。' },
  视频配文: { family: '音视频配文', action: '审核视频配文', use: '只需审核随视频发布的中文配文。' },
  音频配文: { family: '音视频配文', action: '审核音频配文', use: '只需审核随音频发布的中文配文。' },
  长文翻译: { family: '长文翻译', action: '审核长文译稿', use: '通读文章译文，确认后复制全文。' },
  私信回复: { family: '私信回复', action: '审核私信回复', use: '复制回复草稿后，由你在私信中发送。' },
  回复文案: { family: '回复文案', action: '审核回复文案', use: '对照原讨论审核回复内容，确认后复制。' },
  短讯: { family: '短讯翻译', action: '审核短讯译文', use: '审核这条消息的译文，确认后复制。' },
};

export function workFor(t: Task): Work {
  const type = taskType(t);
  return work[type === '文章' ? '长文翻译' : type] ?? {
    family: '其他译稿', action: type === '其他' ? '审核译稿' : '审核' + type + '译文', use: '审核译文，确认后复制。',
  };
}

export const sourceName = (t: Task) =>
  t.privateMessage ? 'Slack 私信' : t.channel ? '#' + t.channel : 'Slack';

export const kindOrder = ['dm', 'channel', 'post', 'article', 'media', 'report', 'other'] as const;
type Kind = typeof kindOrder[number];
export type WorkFilter = Kind | 'any' | 'handled';
export const workNames: Record<WorkFilter, string> = {
  any: '我的待办', dm: '私信回复', channel: '频道回复', post: '帖子翻译', article: '长文翻译',
  media: '音视频', report: '月报', other: '其他跟进', handled: '已处理的跟进',
};

// A caption and its finished cut are one assignment, but their completion states stay separate.
export function hasCaption(note: Followup, rows: Task[]) {
  return note.kind === 'media' && !!note.reviewId && rows.some(t => t.id === note.reviewId && kindOf(t) === 'media');
}

export function kindOf(t: Task): Kind {
  switch (workFor(t).family) {
    case '私信回复': return 'dm';
    case '回复文案': return t.kind === '帖子' ? 'post' : 'other';
    case '帖子翻译': return 'post';
    case '长文翻译': return 'article';
    case '音视频配文': return 'media';
    default: return 'other';
  }
}

export function orderByKind(tasks: Task[]) {
  return kindOrder.flatMap(kind => tasks.filter(t => kindOf(t) === kind));
}

export function byType(items: Task[]) {
  const buckets = new Map<string, Task[]>();
  for (const row of items) {
    const type = taskType(row);
    if (!buckets.has(type)) buckets.set(type, []);
    buckets.get(type)!.push(row);
  }
  return buckets;
}

export function reviewLanes(items: Task[]) {
  const lanes = new Map<string, Task[]>();
  for (const row of items) {
    const lane = !row.completeOnly && row.selection
      ? row.backfill ? '历史补稿' : row.direct ? '点名优先' : '主动选稿'
      : workFor(row).family;
    if (!lanes.has(lane)) lanes.set(lane, []);
    lanes.get(lane)!.push(row);
  }
  for (const [key, tasks] of lanes) {
    if (key === '帖子翻译' || key === '音视频配文')
      lanes.set(key, [...byType(tasks).values()].flat());
  }
  lanes.get('历史补稿')?.sort((a, b) =>
    (b.priority ?? b.historyPriority ?? 0) - (a.priority ?? a.historyPriority ?? 0) ||
    (b.postedAt ?? b.updated) - (a.postedAt ?? a.updated)
  );
  // The first item determines family order. Keep legacy backfills last.
  return new Map([...lanes].sort(([a], [b]) => Number(a === '历史补稿') - Number(b === '历史补稿')));
}

export function orderedTasks(items: Task[]) {
  const sorted = [...items].sort(
    (a, b) =>
      groups.indexOf(groupOf(a)) - groups.indexOf(groupOf(b)) ||
      (actionable(a)
        ? Number(!!a.historyOnly) - Number(!!b.historyOnly) ||
          (a.due || Infinity) - (b.due || Infinity) || Number(!!b.direct) - Number(!!a.direct) ||
          (b.priority ?? 0) - (a.priority ?? 0) || (a.validUntil ?? Infinity) - (b.validUntil ?? Infinity)
        : 0) ||
      (b.copied_at && b.state === 'done' ? b.copied_at : b.updated) -
        (a.copied_at && a.state === 'done' ? a.copied_at : a.updated),
  );
  // Keep the most urgent batch first, and use the displayed order for automatic progression.
  return groups.flatMap(group => {
    const rows = sorted.filter(row => groupOf(row) === group);
    if (group === 'ready') return [...reviewLanes(rows).values()].flat();
    return actionableGroup(group) ? [...byType(rows).values()].flat() : rows;
  });
}

export function nextAction(ordered: Task[], id?: string) {
  const at = ordered.findIndex((i) => i.id === id);
  return ordered.slice(at + 1).find(actionable) ?? ordered.slice(0, Math.max(0, at)).find(actionable);
}

const categories = [
  ['日期与排期', /日期|排期|时区|时刻|哪天|周几|哪一天|何时|截止|\d{1,2}\s*月\s*\d{1,2}\s*[日号]/],
  ['原文变更', /有更新|版本有变|原帖.*更正|更正.*原文|旧工作台的译文|原文.{0,6}(?:改动|更改)/],
  ['数字与单位', /数字|百分比|金额|量级|数值|单位|换算/],
  ['链接', /链接|网址|URL\b/i],
  ['译文完整性', /少译|缺失|遗漏|漏译|偏短|段落|未检测到中文/],
  ['术语与表达', /术语|用词|措辞|译名|语气|表述不/],
] as const;
export function issues(t: Task): string[] {
  const text = (
    t.proof?.status === 'decision'
      ? [t.proof.question || t.proof.note]
      : [t.reason, ...(t.warnings ?? []), ...(t.editor?.findings ?? [])]
  ).join(' ');
  if (t.proof?.status === 'decision' && /撤稿|作废|取消发布|暂不发布|撤下本稿|稿件去留/.test(text))
    return ['稿件去留'];
  const tags: string[] = categories.filter(([, re]) => re.test(text)).map(([name]) => name);
  if (t.extract || t.hasSource === false) tags.unshift('原文提取');
  return tags.length ? tags : ['内容与表述'];
}
export function actionLabel(t: Task) {
  switch (groupOf(t)) {
    case 'ready':
      return '打开终稿';
    case 'compare':
      return '对比版本';
    case 'check':
      return '查看问题';
    case 'retry':
      return t.revisionError ? '检查改稿' : '查看异常';
    case 'working':
      return '查看进度';
    case 'paused':
      return '查看原因';
    case 'done':
      return '查看译文';
    case 'ignored':
      return '查看记录';
  }
}
/** Keep long verification details out of the reading path without truncating them. */
export function proofBrief(t: Task) {
  const summary = t.editor?.summary?.trim();
  if (
    t.proof?.status !== 'verified' ||
    !summary ||
    (!t.proof.preferSummary && Array.from(t.proof.note.trim()).length <= 60)
  )
    return null;
  return { summary, label: t.proof.canUndo ? '已自动修正' : '已校对' };
}

export function promptFor(t: Task) {
  const focus = t.editor?.focus?.trim();
  switch (groupOf(t)) {
    case 'ready':
      if (taskType(t) === '内部提醒') return workFor(t).use;
      if (t.completeOnly && t.excerpt) return t.excerpt;
      if (t.selection) return t.selection;
      if (t.proof?.status === 'verified')
        return proofBrief(t)?.summary || t.proof.note || t.editor?.summary || '校对完成，请通读终稿并复制。';
      return (
        focus ||
        t.editor?.summary ||
        (t.manual ? '已保留你的修改。请通读当前版本，确认后复制。' : '请通读标题和正文，确认后复制。')
      );
    case 'compare':
      return t.hasRevision
        ? '对照原稿和 AI 改稿，决定是否采用。' +
            (t.revisionRequest ? '你的要求是「' + t.revisionRequest + '」' : '')
        : '已保留当前译文。请与新建议稿对照，选定一个版本。';
    case 'check':
      return (
        t.proof?.question ||
        focus ||
        t.proof?.note ||
        t.editor?.findings?.[0] ||
        t.warnings?.[0] ||
        t.reason ||
        '请对照原讨论，确认译文符合最新要求。'
      );
    case 'retry':
      if (t.proof?.status === 'error') return t.proof.note || '自动校对未完成，可重新校对。';
      return t.revisionError || t.warnings?.[0] || t.reason || '译稿未完成，请检查原文后决定是否补做。';
    case 'working':
      if (t.proof?.status === 'pending') return '自动校对中，完成后会自动更新。';
      return t.revising
        ? '正在按你的要求改稿，完成后请对比两个版本。'
        : t.progress || t.reason || '翻译完成后会自动进入待办。';
    case 'paused':
      if (t.completeOnly && t.missingFiles) return '等待 Slack 补齐 ' + t.missingFiles + ' 个附件，补齐后自动更新。';
      return t.reason || t.warnings?.[0] || '暂不复制，请等待原讨论确认。';
    case 'done':
      return '已确认并复制。需要时可以再次复制或重新审核。';
    case 'ignored':
      return t.blocked ? t.warnings?.[0] || '任务已暂停。' : '已移出待办。如需继续，可打开任务手动补做。';
  }
}

export function matches(t: Task, text: string) {
  return (
    !text ||
    [
      t.title,
      t.who,
      t.channel,
      t.platform,
      t.topic,
      t.selection,
      t.kind,
      taskType(t),
      workFor(t).family,
      groupOf(t) === 'ready' ? workFor(t).action : '',
      t.privateMessage ? 'Slack 私信' : '',
      ...(t.proof
        ? [t.proof.note, t.proof.question, ...(t.proof.options ?? []), ...(t.proof.changes ?? [])]
        : [t.reason, t.progress, t.editor?.focus, ...(t.warnings ?? []), ...(t.editor?.findings ?? [])]),
      t.editor?.summary,
      t.revisionRequest,
      titles[groupOf(t)],
      actionLabel(t),
      promptFor(t),
      ...(groupOf(t) === 'check' ? issues(t) : []),
    ]
      .join(' ')
      .toLowerCase()
      .includes(text.trim().toLowerCase())
  );
}
