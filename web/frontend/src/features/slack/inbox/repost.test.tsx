// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as skillsApiModule from '@/features/skills/api';
import { draftsApi } from '@/features/post/drafts';
import { apiClient } from '@/shared/api/client';
import { slackInboxApi } from './api';
import { batchShortVideos } from './repost';
import { RepostView } from './RepostView';
import type { RepostItem } from './types';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

const CID = 'C07BZ1KFT29';
const video = { kind: 'video' as const, file_id: 'F0VIDEO01', label: 'reel.mp4' };

const item = (over: Partial<RepostItem>): RepostItem => ({
  channel_id: CID, channel_name: 'social-media-posts-and-media', thread_ts: '1797129376.007669', author: 'Akash',
  title: 'AI racks', text: '', reply_count: 0, latest_ts: '1797129376.007669', permalink: '', image_count: 0,
  first_image: null, media_links: [], state: 'ready', done: false, draft: null, suggestion: null, ...over,
});

it('batches only selected, not-yet-run Slack videos', () => {
  const items = [
    item({ thread_ts: '1.1', media_links: [video, { kind: 'video', url: 'https://youtu.be/x123456', label: 'yt' }] }),
    item({ thread_ts: '2.2', media_links: [{ kind: 'video', file_id: 'F0VIDEO02', label: 'b.mp4' }] }),
  ];
  expect(batchShortVideos(items, new Set(['F0VIDEO01', 'F0VIDEO02']), new Set(['F0VIDEO02']))).toEqual([
    { channelId: CID, threadTs: '1.1', link: video },
  ]);
});

describe('RepostView', () => {
  let root: Root;
  let host: HTMLDivElement;

  beforeEach(() => {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });

  const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  const button = (text: string) => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes(text))!;

  async function render(items: RepostItem[]) {
    vi.spyOn(slackInboxApi, 'settings').mockResolvedValue({ auto_translate_mentions: true, auto_translate_repost: true });
    vi.spyOn(slackInboxApi, 'repostQueue').mockResolvedValue({ items, auto: true, channels: [CID], days: 3 });
    vi.spyOn(slackInboxApi, 'mediaRuns').mockResolvedValue({ runs: [] });
    vi.spyOn(apiClient, 'get').mockResolvedValue(null as never);
    const onTranslate = vi.fn();
    await act(async () => root.render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><RepostView onOpen={vi.fn()} onTranslate={onTranslate} /></MemoryRouter>
      </QueryClientProvider>,
    ));
    await settle();
    return { onTranslate };
  }

  it('shows pending posts with suggestion, marks sent and skips', async () => {
    const draft = { id: 's_C07BZ1KFT29_1797129376_007669', status: 'draft' as const, auto: true, seen: false, versions: 1, no_post: false };
    const { onTranslate } = await render([
      item({ draft, suggestion: { verdict: 'english', reason: '图里就是全部信息' } }),
      item({ thread_ts: '1797120000.000001', title: 'Old one', state: 'skipped', done: true }),
    ]);
    expect(host.textContent).toContain('#social-media-posts-and-media');
    expect(host.textContent).toContain('发英文原文就行图里就是全部信息');
    expect(host.textContent).toContain('已处理（发了 / 跳过 / 没有要发的）· 1');
    expect(host.textContent).not.toContain('Old one');
    await act(async () => button('看译文').click());
    expect(onTranslate).toHaveBeenCalledWith(CID, '1797129376.007669');
    const sent = vi.spyOn(draftsApi, 'setSent').mockResolvedValue({} as never);
    await act(async () => button('已发').click());
    expect(sent).toHaveBeenCalledWith(draft.id, true);
    const skip = vi.spyOn(slackInboxApi, 'setRepostSkipped').mockResolvedValue({ ok: true, skipped: true });
    await act(async () => button('跳过').click());
    expect(skip).toHaveBeenCalledWith(CID, '1797129376.007669', true);
  });

  it('hands selected short videos to the subtitle agent in one go', async () => {
    await render([
      item({ state: 'no_post', media_links: [video] }),
      item({ thread_ts: '1797120000.000001', media_links: [{ kind: 'video', file_id: 'F0VIDEO02', label: 'b.mp4' }] }),
    ]);
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: true, blob: async () => new Blob(['x'], { type: 'video/mp4' }) } as never);
    const start = vi.spyOn(skillsApiModule, 'startRun').mockResolvedValue({ id: 'run1' } as never);
    const add = vi.spyOn(slackInboxApi, 'addMediaRun').mockResolvedValue({ runs: [] });
    const boxes = host.querySelectorAll<HTMLInputElement>('input[type=checkbox]');
    expect(boxes).toHaveLength(2);
    await act(async () => { boxes[0].click(); boxes[1].click(); });
    expect(host.textContent).toContain('选了 2 条短视频');
    await act(async () => button('交给字幕 Agent').click());
    await settle();
    expect(start).toHaveBeenCalledTimes(2);
    expect(start.mock.calls[0][0]).toMatchObject({ skill: 'video-bilingual-subber', title: '短视频：reel.mp4' });
    expect(add).toHaveBeenCalledWith(CID, '1797129376.007669', expect.objectContaining({ action: 'short', target: 'F0VIDEO01' }));
    expect(host.textContent).not.toContain('选了');
  });
});
