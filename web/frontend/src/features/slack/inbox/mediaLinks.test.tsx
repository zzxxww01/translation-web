// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as skillsApiModule from '@/features/skills/api';
import { apiClient } from '@/shared/api/client';
import { slackInboxApi } from './api';
import { MediaButtons } from './MediaButtons';
import { actionsFor, findMediaLinks, mediaKind, mediaTask, runStateLabel } from './mediaLinks';
import type { SlackMessage } from './types';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

const message = (overrides: Partial<SlackMessage>): SlackMessage => ({
  ts: '1.0', time: '', user_id: 'U1', user_name: 'A', is_me: false, mentions_me: false, subtype: null,
  segments: [], text: '', thread_ts: null, reply_count: 0, latest_reply: null, edited: false,
  files: [], attachments: [], reactions: [], permalink: '', ...overrides,
});

describe('mediaKind', () => {
  it.each([
    ['https://www.youtube.com/watch?v=dQw4w9WgXcQ', 'video'],
    ['https://youtu.be/dQw4w9WgXcQ?si=abc', 'video'],
    ['https://m.youtube.com/shorts/dQw4w9WgXcQ', 'video'],
    ['https://podcasts.apple.com/us/podcast/dwarkesh/id1516093381?i=1000650000000', 'podcast'],
    ['https://open.spotify.com/episode/4rOoJ6Egrf8K2IrywzwOMk', 'podcast'],
    ['https://www.xiaoyuzhoufm.com/episode/66a1b2c3d4', 'podcast'],
    ['https://www.youtube.com/@SemiAnalysis', null],
    ['https://open.spotify.com/show/abc', null],
    ['https://evil-youtube.com/watch?v=x', null],
    ['not a url', null],
  ])('%s → %s', (url, kind) => expect(mediaKind(url)).toBe(kind));
});

it('finds links and uploaded media files, preferring card titles', () => {
  const links = findMediaLinks([
    message({ segments: [{ type: 'link', url: 'https://youtu.be/dQw4w9WgXcQ', text: 'https://youtu.be/dQw4w9WgXcQ' }] }),
    message({
      attachments: [{ service_name: 'YouTube', title: 'Jensen keynote', title_link: 'https://youtu.be/dQw4w9WgXcQ', text: '' }],
      files: [
        { id: 'F1', name: 'clip.mp4', mimetype: 'video/mp4', is_image: false, url: '/api/slack-inbox/files/F1' },
        { id: 'F2', name: 'chart.png', mimetype: 'image/png', is_image: true, url: '/api/slack-inbox/files/F2' },
      ],
    }),
  ]);
  expect(links).toEqual([
    { kind: 'video', url: 'https://youtu.be/dQw4w9WgXcQ', label: 'Jensen keynote' },
    { kind: 'video', file_id: 'F1', label: 'clip.mp4' },
  ]);
});

it('maps each media kind to the right agents and messages', () => {
  expect(actionsFor({ kind: 'video' })).toEqual(['subtitle', 'podcast']);
  expect(actionsFor({ kind: 'video', file_id: 'F0VIDEO01' })).toEqual(['short', 'subtitle']);
  expect(actionsFor({ kind: 'podcast' })).toEqual(['transcript', 'podcast']);
  const short = mediaTask({ kind: 'video', file_id: 'F0VIDEO01', label: 'reel.mp4' }, 'short');
  expect(short.skill).toBe('video-bilingual-subber');
  expect(short.message).toContain('只要中文字幕');
  expect(short.message).toContain('小红书');
  const link = { kind: 'video' as const, url: 'https://youtu.be/x123456', label: 'keynote' };
  expect(mediaTask(link, 'subtitle')).toEqual({
    skill: 'video-bilingual-subber', message: '给这个视频加中英双语字幕，烧进视频：https://youtu.be/x123456', title: '字幕：keynote',
  });
  expect(mediaTask({ kind: 'audio', file_id: 'F3', label: 'ep.m4a' }, 'podcast').skill).toBe('podcast-cn-dubber');
  expect(mediaTask({ kind: 'audio', file_id: 'F3', label: 'ep.m4a' }, 'podcast').message).toContain('（见附件）');
});

it('labels run states', () => {
  const run = (over: object) => ({ id: 'r', skill: 's', title: '', status: 'idle', created_at: 0, updated_at: 0,
    session_id: null, error: null, ...over }) as never;
  expect(runStateLabel(null).text).toBe('对话已删除');
  expect(runStateLabel(run({ status: 'running' })).text).toBe('进行中');
  expect(runStateLabel(run({ status: 'idle', busy: true })).text).toBe('进行中');
  expect(runStateLabel(run({ status: 'idle', awaiting_reply: true })).text).toBe('等你确认');
  expect(runStateLabel(run({ status: 'idle' })).text).toBe('已完成');
  expect(runStateLabel(run({ status: 'error' })).text).toBe('出错了');
});

describe('MediaButtons', () => {
  let root: Root;
  let host: HTMLDivElement;
  const link = { kind: 'video' as const, url: 'https://youtu.be/dQw4w9WgXcQ', label: 'keynote' };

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

  function Where() {
    const location = useLocation();
    return <div>at {location.pathname}{location.search}</div>;
  }

  async function render() {
    await act(async () => root.render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/slack']}>
          <Routes>
            <Route path="/slack" element={<MediaButtons links={[link]} channelId="C07BZ1KFT29" threadTs="1797129376.007669" />} />
            <Route path="/skills" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    ));
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  }

  it('starts the subtitle agent, remembers it on the thread and opens the Claude page', async () => {
    vi.spyOn(slackInboxApi, 'mediaRuns').mockResolvedValue({ runs: [] });
    const add = vi.spyOn(slackInboxApi, 'addMediaRun').mockResolvedValue({ runs: [] });
    const start = vi.spyOn(skillsApiModule, 'startRun').mockResolvedValue({ id: 'run1' } as never);
    await render();
    const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('加中英字幕：keynote'))!;
    await act(async () => { button.click(); });
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
    expect(start).toHaveBeenCalledWith(expect.objectContaining({
      skill: 'video-bilingual-subber', files: [], autoReplyMinutes: 10,
      message: '给这个视频加中英双语字幕，烧进视频：https://youtu.be/dQw4w9WgXcQ',
    }));
    expect(add).toHaveBeenCalledWith('C07BZ1KFT29', '1797129376.007669', {
      run_id: 'run1', action: 'subtitle', target: 'https://youtu.be/dQw4w9WgXcQ', label: 'keynote',
    });
    expect(host.textContent).toBe('at /skills?run=run1');
  });

  it('shows the state of a task already started from this thread', async () => {
    vi.spyOn(slackInboxApi, 'mediaRuns').mockResolvedValue({ runs: [
      { run_id: 'run1', action: 'subtitle', target: 'https://youtu.be/dQw4w9WgXcQ', label: 'keynote', at: 1 },
    ] });
    vi.spyOn(apiClient, 'get').mockResolvedValue({ id: 'run1', status: 'idle', awaiting_reply: true } as never);
    const start = vi.spyOn(skillsApiModule, 'startRun');
    await render();
    expect(host.textContent).toContain('加中英字幕 · 等你确认 · keynote');
    expect(host.textContent).toContain('做中文播客：keynote');  // 另一个动作还没做
    await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('等你确认'))!.click());
    expect(start).not.toHaveBeenCalled();
    expect(host.textContent).toBe('at /skills?run=run1');
  });
});
