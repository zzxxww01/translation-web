// @vitest-environment jsdom
import { expect, it } from 'vitest';
import { archiveDate, buildRows, filterRows, separateTitle } from './deliveryRows';
import type { ReviewBoard, ReviewSummary, Followup, Delivery, Step } from './api';

const post = (id: string, fields: Partial<ReviewSummary> = {}) => ({
  id, version: '12', taskType: '图文帖', title: id, kind: '帖子', state: 'ready', postedAt: 42, chars: 100, ...fields,
} as ReviewSummary);
const meta = (fields: Partial<Delivery> = {}): Delivery => ({
  titleStamp: 'title', bodyStamp: 'body', mediaStamp: 'image', imageCount: 2, origin: '手改稿', screens: [], ...fields,
});
const msg = (id: string, fields: Partial<Followup> = {}) => ({
  id, version: id, title: id, kind: 'channel', state: 'open', author: 'A', postedAt: 30, draft: 'Hello', ...fields,
} as Followup);
const board = (items: ReviewSummary[]): ReviewBoard => ({
  items, enabled: true, sync: {} as ReviewBoard['sync'],
  workspace: { owner: 'one', posts: Object.fromEntries(items.map(i => [i.id, meta()])), usage: {}, articles: [] },
});
const stamp = (stamp: string) => ({ at: 77, stamp });

it('finds an earlier edition by year or original title without moving it into the daily queue', () => {
  const data = board([]);
  const earlier = { kind: 'article', archiveKind: 'library', historyOnly: true } as const;
  data.workspace!.articles = [
    msg('archive-2025', { ...earlier, postedAt: Date.UTC(2025, 10, 4) / 1000, originalTitle: 'Older GPU' }),
    msg('archive-2021', { ...earlier, postedAt: Date.UTC(2021, 10, 1) / 1000 }),
    msg('archive-new', { ...earlier, archiveKind: 'translated' }),
  ];
  const all = buildRows(data);
  const filter = { category: 'history', kind: 'article', edition: 'library' } as const;
  expect(filterRows(all, {})).toEqual([]);
  expect(filterRows(all, filter).map(r => r.lane)).toEqual(['library', 'library']);
  expect(filterRows(all, { ...filter, year: '2021' }).map(r => r.id)).toEqual(['archive-2021']);
  expect(filterRows(all, { ...filter, year: '2021', query: 'older' })).toEqual([]);
  expect(filterRows(all, { ...filter, edition: 'translated' }).map(r => r.id)).toEqual(['archive-new']);
  expect(filterRows(all, { query: 'older gpu' })[0].id).toBe('archive-2025');
});

it('keeps prepared archive files out of active media queues and distinguishes caption-only archives', () => {
  const data = board([post('new', { taskType: '视频配文' }), post('old', { historyOnly: true, taskType: '视频配文' }),
    post('caption', { historyOnly: true, taskType: '视频配文' })]);
  data.workspace!.posts.old = meta({ collection: 'social', imageCount: 0,
    pack: { kind: 'subtitle', count: 3, sha: 'x', sets: [['A'], ['B', 'C']] } });
  data.workspace!.posts.caption = meta({ imageCount: 0 });
  const rows = buildRows(data);
  expect(rows.find(x => x.id === 'new')?.action).toEqual('等待字幕成片');
  expect(rows.find(x => x.id === 'old')?.action).toEqual('2 条配文 · 3 份字幕');
  expect(rows.find(x => x.id === 'old')?.steps.media).toBe('x');
  expect(rows.find(x => x.id === 'caption')?.action).toEqual('取视频配文');
  expect(rows.find(x => x.id === 'caption')?.steps.media).toBeUndefined();
  expect(filterRows(rows, { category: 'history', collection: 'social' }).map(r => r.id)).toEqual(['old']);
  expect(filterRows(rows, {}).map(r => r.id)).toEqual(['new']);
});

it('uses the full date for older work without inventing a time of day', () => {
  expect(archiveDate(Date.parse('2025-12-30T16:00:00Z') / 1000)).toBe('2025/12/31');
  expect(archiveDate(0)).toBe('');
});

it('keeps single platform progress through a copy record, then only reopens the changed part', () => {
  const data = board([post('p', { platform: '小红书', state: 'done' })]);
  const usage: Partial<Record<Step, ReturnType<typeof stamp>>> = { body: stamp('body') };
  data.workspace!.usage.p = { xhs: usage };
  expect(buildRows(data)[0].lane).toBe('resume');
  usage.media = stamp('image');
  usage.title = stamp('title');
  expect(buildRows(data)[0].lane).toBe('taken');
  data.workspace!.posts.p.bodyStamp = 'b2';
  const row = buildRows(data)[0];
  expect(row.lane).toBe('resume');
  expect(row.pending).toEqual(['body']);
  expect(row.changed).toEqual(['body']);
  expect(buildRows(data, { p: 'wechat' })[0].pending).toEqual(['media', 'title', 'body']);
  expect(data.items[0].state).toBe('done');
});

it('distinguishes evidence from confirmation, keeps archives searchable and does not count old articles as new', () => {
  const data = board([post('one'), post('two', { historyOnly: true })]);
  data.workspace!.posts.one = meta({ screens: [{ id: 'f', at: 55 }], aliases: ['以前的标题'], original: 'New product' });
  data.workspace!.articles.push(msg('old', { kind: 'article', historyOnly: true }));
  const rows = buildRows(data);
  expect(rows.find(r => r.id === 'one')?.lane).toBe('receipt');
  expect(filterRows(rows, {}).map(r => r.id)).toEqual(['one']);
  expect(filterRows(rows, { query: '以前的标题' })).toHaveLength(1);
  expect(filterRows(rows, { query: 'new PRODUCT' })).toHaveLength(1);
  expect(filterRows(rows, { query: 'two' })).toHaveLength(1);
  expect(filterRows(rows, { kind: 'article' })).toHaveLength(0);
  expect(filterRows(rows, { category: 'history', kind: 'article' }).map(r => r.id)).toEqual(['old']);
  expect(filterRows(rows, { category: 'history' })).toHaveLength(2);
});

it('pairs only explicitly linked replies and joins a caption to its finished video', () => {
  const data = board([post('caption', { taskType: '视频配文' })]);
  data.monthly = { period: '2026-12', due: '2027-01-01', status: 'due', missing: ['公众号'] };
  data.followups = [
    msg('dm', { kind: 'dm', linkedId: 'request', acknowledgedAt: 40 }), msg('request', { direct: true }), msg('separate'),
    msg('media', { kind: 'media', reviewId: 'caption', production: [
      { key: 'v1', job: 'j', kind: 'subtitle', label: '', message: '', state: 'ready', files: ['字幕.mp4'] },
    ] }),
  ];
  const rows = buildRows(data);
  expect(rows).toHaveLength(4);
  expect(rows[0].kind).toBe('report');
  expect(rows.find(r => r.id === 'dm')?.related?.id).toBe('request');
  expect(filterRows(rows, { kind: 'channel', direct: true }).map(r => r.id)).toEqual(['dm']);
  expect(rows.find(r => r.id === 'caption')?.related?.production?.[0].job).toBe('j');
});

it('extracts only the first standalone heading and keeps nested images, subheadings and text intact', () => {
  const html = '<section><h1><span>A &amp; B</span></h1><p>Hello</p><img src="/a"><h1>Next</h1></section>';
  expect(separateTitle(html)).toEqual({ title: 'A & B', body: '<section><p>Hello</p><img src="/a"><h1>Next</h1></section>' });
  const paragraph = '<section><p>Start</p><h1>Later</h1></section>';
  expect(separateTitle(paragraph)).toEqual({ title: '', body: paragraph });
  const graphic = '<section><h1><img src="/a">Start</h1><p>End</p></section>';
  expect(separateTitle(graphic).body).toBe(graphic);
});


it('keeps a paired reply in progress until each destination was taken, even if drafts arrived at different times', () => {
  const data = board([]);
  data.followups = [msg('dm', { kind: 'dm', linkedId: 'room', draft: 'DM' }), msg('room', { draft: 'Channel' })];
  data.workspace!.usage.dm = { slack: { reply: stamp('dm') } };
  expect(buildRows(data)[0]).toMatchObject({ lane: 'resume', action: '还差频道回复' });
  data.workspace!.usage.room = { slack: { reply: stamp('room') } };
  expect(buildRows(data)[0].lane).toBe('taken');
  data.followups[0].version = 'changed';
  expect(buildRows(data)[0]).toMatchObject({ lane: 'resume', action: '还差私信回复' });
  data.followups[0].version = 'dm';
  data.followups[1].draft = '';
  data.followups[1].production = [{ key: 'reply', kind: 'reply', state: 'running', label: '', message: '' }];
  expect(buildRows(data)[0].lane).not.toBe('taken');
});

it('keeps historical copies, prepared excerpts and missing images separate from today', () => {
  const data = board([]);
  data.workspace!.articles = [msg('archive-story', { kind: 'article', historyOnly: true, originalTitle: 'My Test',
    production: [{ key: 'r', project: 'archive-story', kind: 'article', state: 'ready', label: 'Astra · 节选', message: '' }] })];
  data.workspace!.supplements = [{ project: 'original', version: 'old', title: '以前的稿', model: '', patches: [],
    galleries: [{ position: 5, figures: ['one.png', 'two.png', 'three.png'] }] }];
  const rows = buildRows(data);
  expect(filterRows(rows, {})).toHaveLength(0);
  expect(filterRows(rows, { kind: 'article' })).toHaveLength(0);
  expect(filterRows(rows, { category: 'history', kind: 'article' })).toHaveLength(2);
  expect(filterRows(rows, { query: 'my test' })[0].tag).toContain('节选');
  expect(rows.find(r => r.supplement)?.action).toContain('2 张补图');
});

it('counts a restored article and its extra figures once and scopes archive filters to longform history', () => {
  const data = board([]);
  const archived = { kind: 'article', historyOnly: true } as const;
  data.workspace!.articles = [
    msg('current', { kind: 'article' }), msg('library-other', archived),
    msg('archive-manual', { ...archived, archiveKind: 'saved' }),
    msg('archive-fresh', { ...archived, archiveKind: 'translated' }),
    msg('archive-fixed', { ...archived, archiveKind: 'restored', sentProject: 'original' }),
  ];
  data.workspace!.supplements = [{ project: 'original', version: 'old', title: '以前的稿', model: '', patches: [],
    galleries: [{ position: 5, figures: ['one.png', 'two.png'] }] }];
  const rows = buildRows(data);
  const history = { kind: 'article', category: 'history' } as const;
  expect(rows).toHaveLength(5);
  expect(filterRows(rows, { kind: 'article' }).map(r => r.id)).toEqual(['current']);
  expect(filterRows(rows, history)).toHaveLength(4);
  expect(filterRows(rows, { ...history, edition: 'translated' }).map(r => r.id)).toEqual(['archive-fresh']);
  expect(filterRows(rows, { ...history, edition: 'saved' })).toHaveLength(2);
  const fixed = filterRows(rows, { ...history, edition: 'restored' });
  expect(fixed).toHaveLength(1);
  expect(fixed[0].addendum?.version).toBe('old');
  expect(fixed[0].supplement).toBeUndefined();
  expect(filterRows(rows, { kind: 'article', edition: 'restored' })[0].id).toBe('current');
  expect(filterRows(rows, { query: '以前的稿' })[0].id).toBe('archive-fixed');
});


it('retains only step stamps for local articles when Slack is disconnected', async () => {
  const { localProgress } = await import('./localProgress');
  sessionStorage.clear();
  expect(localProgress('sa-x')).toEqual({});
  expect(localProgress('sa-x', { platform: 'wechat', step: 'title', stamp: 'v1' }).wechat?.title?.stamp).toBe('v1');
  expect(localProgress('sa-y')).toEqual({});
  localProgress('sa-x', { platform: 'wechat', step: 'body', stamp: 'v3' });
  expect(localProgress('sa-x').wechat?.title?.stamp).toBe('v1');
  localProgress('sa-x', { platform: 'wechat', step: 'body', stamp: '' });
  expect(localProgress('sa-x').wechat?.body).toBeUndefined();
});
