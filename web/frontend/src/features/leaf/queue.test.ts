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

import { projectFlow, staleOutputs, deliveryStatus } from './workflow';
import { connections, searchFiles } from './picker';
import type { Job, Asset, RecordEntry } from './api';

it('keeps earlier stale outputs, active jobs and each pending delivery reachable together', () => {
  const task = (id: string, action: string, props: Partial<Job> = {}) =>
    ({ id, action, options: {}, state: 'done', files: ['file.mp4'], asset: 'a', ...props }) as Job;
  const p = {
    id: 'p',
    title: 'a',
    threads: [],
    assets: ['a'],
    publications: {},
    rows: [],
    jobs: [
      task('old', 'subtitle', { stale: true }),
      task('mp3', 'podcast'),
      task('zh', 'transcript'),
      task('cut', 'render', { state: 'working' }),
    ],
  } as unknown as Project;
  const board: Board = {
    projects: { p },
    assets: {},
    deliveries: { 'job:mp3': { version: 'mp3', stage: 'ready' } as RecordEntry },
  };
  const flow = projectFlow(p, board);
  expect(flow.label).toBe('1 版需更新');
  expect(flow.steps.sort()).toEqual(['需留意', '进行中', '待交付', '待审核'].sort());
  p.jobs.push(task('replace', 'subtitle'));
  expect(staleOutputs(p)).toHaveLength(0);
  expect(projectFlow(p, board).stage).toBe('进行中');
  expect(
    deliveryStatus(
      { kind: 'post', item: 'd', version: '3' },
      { 'post:d': { version: '2', stage: 'delivered' } as RecordEntry },
    ),
  ).toEqual(['需留意', '稿件已改']);
});
it('searches intermediate file names, distinguishes revisions and never links by name alone', () => {
  const item = {
    channel: 'C',
    thread: 'T',
    target: 'F',
    version: '1',
    name: 'c',
    kind: 'video',
    label: 'EP.4.MP4',
    at: 1,
  };
  const latest = { ...item, version: '2' };
  const a = { ...item, id: 'a', file_id: 'F' } as unknown as Asset;
  const p = { id: 'p', title: 'episode', assets: ['a'], threads: [] } as unknown as Project;
  expect(searchFiles([item], ' ep.4.mp4 ')).toEqual([item]);
  expect(sources([item, latest, latest], { assets: { a }, projects: { p } }).map((v) => v.label)).toEqual([
    '发现新版',
  ]);
  expect(connections(a, [p], { a }, '', '')[0].exact).toBe(true);
  expect(connections({ ...a, version: '2' }, [p], { a }, '', '')[0].reason).toBe('同一素材的其他版本');
  expect(connections({ ...a, target: 'X' }, [p], { a }, '', '')[0].exact).toBe(false);
  expect(connections({ ...a, label: 'ep.5.mp4', target: 'X' }, [p], { a }, '', '')).toHaveLength(0);
});
