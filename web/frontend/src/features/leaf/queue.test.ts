import { expect, it } from 'vitest';
import { sources, tasks, type Incoming } from './queue';
import type { Board, Project } from './api';
import type { DraftSummary } from '../post/drafts';
import type { RunMeta } from '../skills/types';

it('deduplicates linked drafts and production runs without marking anything sent', () => {
  const p = {
    id: 'x',
    title: '项目',
    assets: [],
    rows: [],
    threads: [['c', 't']],
    jobs: [{ run_id: 'r', state: 'working' }],
    hold: {},
    publications: {},
  } as unknown as Project;
  const drafts = [
    { id: 'd', slack: { channel_id: 'c', thread_ts: 't' } },
    { id: 'old', sent_auto: true },
    { id: 'other', title: '本地草稿' },
  ] as unknown as DraftSummary[];
  const result = tasks(
    { projects: { x: p }, assets: {} },
    drafts,
    [
      { id: 'a', title: '文章' },
      { id: 's', title: '已发', sent_at: '1' },
    ],
    [
      { id: 'r', status: 'running' },
      { id: 'i', status: 'idle' },
    ] as RunMeta[],
  );
  expect(result.map((t) => t.key).sort()).toEqual(['article:a', 'post:other', 'project:x']);
  expect(result.find((t) => t.project)?.label).toBe('暂停发布');
});
it('keeps new file versions and links audio and video to the right Slack discussion', () => {
  const v = {
    target: 'F1',
    version: '1',
    channel: 'C42',
    thread: '111.12',
    kind: 'audio',
    label: 'Talk',
    at: 12,
    name: 'media',
  };
  const items: Incoming[] = [
    v,
    { ...v, version: '2' },
    { ...v, kind: 'video', target: 'https://youtu.be/clip?t=9&v=1' },
  ];
  const rows = sources(items, { assets: { a: { target: 'F1', version: '1' } } } as unknown as Board);
  expect(rows.map((r) => r.group)).toEqual(['音频', '视频']);
  const params = new URL(rows[1].to, 'https://example.org').searchParams;
  expect(params.get('target')).toEqual(items[2].target);
  expect(params.get('thread')).toBe('111.12');
});
