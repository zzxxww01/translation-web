import { describe, it, expect } from 'vitest';
import { groupOf, issues, promptFor, nextAction, orderedTasks, actionable } from './taskGroups';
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
    expect(list.map((i) => i.id)).toEqual(['ready', 'd', 'c', 'blocked']);
    expect(nextAction(list, 'ready')?.id).toBe('d');
    expect(nextAction(list.slice(2), 'c')).toBeUndefined();
    expect(nextAction(list, 'c')?.id).toBe('ready');
  });
});
