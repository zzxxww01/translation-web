import { describe, it, expect } from 'vitest';
import { groupOf, issues, promptFor, nextAction, orderedTasks, actionable, matches } from './taskGroups';
import type { ReviewSummary } from './api';

const make = (id: string, props: Partial<ReviewSummary> = {}): ReviewSummary => ({
  id,
  title: '译文',
  state: 'check',
  version: '2',
  kind: '短讯',
  channel: 'test',
  who: '',
  updated: 10,
  reason: '',
  progress: '',
  chars: 110,
  manual: false,
  copied_at: null,
  slack_url: '',
  draft_id: '',
  ...props,
});

describe('task agenda', () => {
  it('keeps incomplete media out of ready-to-copy results', () => {
    const item = make('missing', { state: 'ready', completeOnly: true, missingFiles: 2 });
    expect(groupOf(item)).toEqual('paused');
    expect(promptFor(item)).toContain('补齐 2 个附件');
    expect(actionable(item)).toBe(false);
  });
  it('uses current editorial priority in each lane, including automatic review progression', () => {
    const r = { state: 'ready', selection: '已放行' } as const;
    const ranked = orderedTasks([
      make('new', { ...r, priority: 72, updated: 6200 }),
      make('urgent', { ...r, priority: 98, updated: 20 }),
      make('direct', { ...r, priority: 87, direct: true }),
      make('best', { ...r, priority: 99, direct: true, updated: 2 }),
    ]);
    expect(ranked.map(t => t.id)).toEqual(['best', 'direct', 'urgent', 'new']);
    expect(nextAction(ranked, 'direct')?.id).toBe('urgent');
  });
  it('reviews the strongest historical items first even if an older mention or date would invert them', () => {
    const ready = { state: 'ready', selection: '可独立阅读' } as const;
    const dated = { ...ready, backfill: true };
    const tasks = orderedTasks([
      make('oldMention', { ...dated, historyPriority: 74, direct: true, updated: 500 }),
      make('today', { ...ready, updated: 30 }),
      make('guide', { ...dated, historyPriority: 85, updated: 200 }),
      make('urgent', { ...ready, direct: true }),
      make('best', { ...dated, historyPriority: 96, updated: 100 }),
      make('sent', { ...dated, blocked: true, historyPriority: 100, reason: '小红书已发布' }),
    ]);
    expect(tasks.filter(actionable).map(t => t.id)).toEqual(['urgent', 'today', 'best', 'guide', 'oldMention']);
    expect(nextAction(tasks, 'best')?.id).toBe('guide');
    expect(promptFor(tasks[5])).toBe('小红书已发布');
  });
  it('finds an editorial topic without changing the post format or queue order', () => {
    const item = make('chip', { state: 'ready', selection: '已公开', topic: '芯片与供应链', taskType: '图文帖' });
    expect(matches(item, '芯片与供应链')).toBe(true);
    expect(matches(item, '图文帖')).toBe(true);
  });
  it('keeps released assignments before proactive picks of the same type and searches reasons', () => {
    const a = make('first', { state: 'ready', taskType: '视频配文', direct: true, selection: '指定竖版', platform: '小红书' });
    const b = make('second', { state: 'ready', taskType: '图文帖', direct: true, selection: '有新要求' });
    const c = make('last', { state: 'ready', taskType: '视频配文', selection: '原帖已公开', updated: 30 });
    expect(orderedTasks([a, b, c]).map(t => t.id)).toEqual(['first', 'second', 'last']);
    expect(matches(a, '小红书')).toBe(true);
    expect(promptFor(a)).toContain('指定竖版');
  });
  it('only hands off decisions and final reviews, excluding pending and failed checks', () => {
    const pending = make('p', { state: 'ready', proof: { status: 'pending', note: '校对中' } });
    const retry = make('e', { proof: { status: 'error', note: '校对超时' } });
    const decision = make('d', {
      proof: {
        status: 'decision',
        note: '有两个版本',
        question: '哪个是最终日期？',
        options: ['二月', '三月'],
      },
    });
    const final = make('f', {
      state: 'ready',
      proof: { status: 'verified', note: '已更正链接', changes: ['地址改成新版'] },
      editor: { summary: '请核对网址', focus: '旧提示', findings: [], evidence: [] },
    });
    expect([pending, retry, decision, final].map(groupOf)).toEqual(['working', 'retry', 'check', 'ready']);
    expect([pending, retry, decision, final].filter(actionable)).toEqual([decision, final]);
    expect(promptFor(decision)).toBe('哪个是最终日期？');
    expect(issues(decision)).toContain('日期与排期');
    expect(promptFor(final)).toBe('已更正链接');
    expect(matches(decision, '二月')).toBe(true);
    expect(matches(final, '新版')).toBe(true);
    expect(matches(final, '旧提示')).toBe(false);
    expect(groupOf({ ...pending, blocked: true })).toBe('paused');
    expect(groupOf({ ...decision, hasRevision: true })).toBe('compare');
  });
  it('labels the actual decision without surfacing checks that have already passed', () => {
    const row = make('d', {
      proof: {
        status: 'decision',
        note: '已确认标题、数字、链接与原文一致。',
        question: '作者建议撤稿，要保留本稿吗？',
        options: ['撤稿', '保留当前稿件'],
      },
    });
    expect(issues(row)).toEqual(['稿件去留']);
    expect(issues(make('e', { proof: { ...row.proof!, question: '该采用哪版译名？' } }))).toEqual([
      '术语与表达',
    ]);
  });
  it('keeps status and editorial work separate, including stale flags', () => {
    const tasks = [
      make('ignored', { state: 'ignored', blocked: true }),
      make('paused', { blocked: true, failed: true }),
      make('writing', { state: 'ready', revising: true }),
      make('job', { state: 'working' }),
      make('done', { state: 'done', hasSuggestion: true }),
    ];
    expect(tasks.map(groupOf)).toEqual(['ignored', 'paused', 'working', 'working', 'done']);
    expect(tasks.filter(actionable)).toEqual([]);
    expect(nextAction(tasks, tasks[0].id)).toBeUndefined();
  });
  it('explains concrete tasks and keeps all validation reasons', () => {
    const row = make('a', {
      warnings: ['数字或百分比与原文有差异', '正文链接与原文不一致'],
      editor: { summary: '发布会', focus: '请确认 12% 还是 15%', findings: [], evidence: [] },
    });
    expect(issues(row)).toEqual(['数字与单位', '链接']);
    expect(promptFor(row)).toContain('12%');
    expect(groupOf(make('b', { hasSuggestion: true }))).toBe('compare');
    expect(groupOf(make('m', { hasRevision: true, state: 'ready' }))).toBe('compare');
    expect(groupOf(make('c', { chars: 0 }))).toBe('retry');
    expect(groupOf(make('d', { extract: true }))).toBe('check');
    expect(groupOf(make('e', { state: 'ready', revisionError: '改稿失败' }))).toBe('retry');
  });
  it('orders the same way for display and keyboard progression without cycling on one task', () => {
    const list = orderedTasks([
      make('blocked', { blocked: true }),
      make('c'),
      make('ready', { state: 'ready' }),
      make('d', { direct: true }),
    ]);
    expect(list.map((i) => i.id)).toEqual(['d', 'c', 'ready', 'blocked']);
    expect(nextAction(list, 'ready')?.id).toBe('d');
    expect(nextAction(list.slice(2), 'ready')).toBeUndefined();
    expect(nextAction(list, 'c')?.id).toBe('ready');
  });
});
