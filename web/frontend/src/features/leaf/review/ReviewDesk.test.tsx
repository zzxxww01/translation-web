// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { apiClient } from '@/shared/api/client';
import { ReviewDesk } from './ReviewDesk';
import { boardKey, type ReviewItem } from './api';

const notice = vi.hoisted(() => vi.fn());
// jsdom lacks the browser's native dialog methods.
HTMLDialogElement.prototype.showModal ??= () => {};
HTMLDialogElement.prototype.close ??= () => {};
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: notice, error: vi.fn() }) }));
vi.mock('@/components/layout/HeaderSlot', () => ({
  PageActions: ({ children }: { children: React.ReactNode }) => children,
}));

const createItem = (id: string): ReviewItem => ({
  id,
  version: '1',
  title: '标题 ' + id,
  kind: '帖子',
  channel: 'test',
  who: '',
  updated: 1,
  state: 'ready',
  reason: '',
  progress: '',
  chars: 2,
  manual: false,
  copied_at: null,
  slack_url: '',
  draft_id: '',
  body: '译文 ' + id,
  source: 'Original ' + id,
  checks: [],
  warnings: [],
  stages: [],
  suggestion: '',
  thread: [],
});
let root: Root, container: HTMLDivElement, client: QueryClient, items: ReviewItem[];
const writeText = vi.fn();
const board = () => ({ enabled: true, items, sync: { last_sync: 1 } });
const btn = (name: string) =>
  Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes(name))!;
const renderUpdates = async (perform: () => void) => {
  await act(async () => {
    perform();
    await new Promise((resolve) => setTimeout(resolve, 10));
  });
};
beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  items = [createItem('a'), createItem('b')];
  vi.spyOn(apiClient, 'get').mockImplementation(async (path) =>
    path === '/review' ? board() : items.find((i) => path.endsWith('/' + i.id)),
  );
  vi.spyOn(apiClient, 'post').mockImplementation(async (path, body) => {
    const change = body as { op: string; version: string };
    const current = items.find((i) => path.endsWith('/' + i.id))!;
    expect(current.version).toBe(change.version);
    const updated: ReviewItem = {
      ...current,
      version: String(+current.version + 1),
      state: change.op === 'copy' ? 'done' : 'ready',
    };
    items = items.map((i) => (i.id === updated.id ? updated : i));
    return updated;
  });
  client = new QueryClient();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  const router = createMemoryRouter([{ path: '/', element: <ReviewDesk /> }]);
  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
  );
  await renderUpdates(() => {});
  await renderUpdates(() => {});
});
afterEach(async () => {
  await act(async () => root.unmount());
  client.clear();
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  Reflect.deleteProperty(navigator, 'clipboard');
});

it('opens the next translation and undoes only the recorded copy', async () => {
  await renderUpdates(() => btn('确认并复制').click());
  await renderUpdates(() => {});
  expect(writeText).toHaveBeenCalledWith('译文 a');
  expect(container.querySelector('.headline')?.textContent).toContain('标题 b');
  expect(items[0].state).toBe('done');
  await renderUpdates(() => notice.mock.calls[0][1].action.onClick());
  expect(items[0].state).toBe('ready');
  expect(writeText).toHaveBeenCalledTimes(1);
});

it('keeps failed draft text editable without offering premature approval or restore', async () => {
  items = [
    { ...items[0], state: 'check', failed: true, version: '2', manual: true, stages: ['未完成的译稿'] },
    items[1],
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => {});
  expect(btn('手动补做')).toBeTruthy();
  expect(btn('已核对，保留此稿')).toBeFalsy();
  await renderUpdates(() => btn('编辑').click());
  expect(container.querySelector('textarea')?.value).toBe('译文 a');
  expect(btn('恢复自动译稿')).toBeFalsy();
});

it('reports missing Slack replies even during successful polling and shows legacy gaps', async () => {
  const sync = {
    last_sync: 2,
    conversations: 20,
    history_complete: 20,
    threads: 2592,
    threads_complete: 176,
    legacy_pending: 8,
    legacy_unavailable: 3,
    gaps: 0,
    retry_after: 180,
    error: '',
  };
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), sync }));
  expect(container.textContent).toContain('Slack 补齐中');
  expect(container.textContent).toContain('已读取 176 / 2592 条讨论');
  await renderUpdates(() => btn('Slack 补齐中').click());
  expect(container.textContent).toContain('待核验旧会话');
  expect(container.textContent).toContain('无权或无法确认的旧会话');
  expect(container.textContent).not.toContain('下次重试');
});

it('keeps an open edit when polling detects a new version and blocks stale saves', async () => {
  await renderUpdates(() => btn('编辑').click());
  const input = container.querySelector('textarea')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '我的改动');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  items = [{ ...items[0], body: '新的内容', version: '2' }, items[1]];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(input.value).toBe('我的改动');
  expect(btn('保存修改').disabled).toBe(true);
  expect(container.textContent).toContain('已有更新');
  expect(apiClient.post).not.toHaveBeenCalled();
});
