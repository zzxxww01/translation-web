// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { defaultScheduler, notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { apiClient } from '@/shared/api/client';
import { ReviewDesk } from './ReviewDesk';
import { DeskReturn } from '@/components/layout/DeskLinks';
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
let router: ReturnType<typeof createMemoryRouter>;
const writeText = vi.fn();
const board = () => ({
  enabled: true,
  items,
  sync: {
    last_sync: 1,
    conversations: 1,
    history_complete: 1,
    threads: 2,
    threads_complete: 2,
    retry_after: 0,
    gaps: 0,
    error: '',
  },
});
const btn = (name: string) =>
  Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes(name))!;
const renderUpdates = async (perform: () => void) => {
  await act(async () => {
    perform();
  });
};
const waitForButton = (name: string) =>
  vi.waitFor(() => {
    const button = btn(name);
    expect(button, name).toBeTruthy();
    expect(button.disabled, name).toBe(false);
    return button;
  });
const openTask = async (title = '标题 a', action = '确认并复制') => {
  const row = await waitForButton(title);
  await renderUpdates(() => row.click());
  await waitForButton(action);
  expect(container.querySelector('.headline')?.textContent).toContain(title);
};
const searchField = () => container.querySelector<HTMLInputElement>('input[aria-label="搜索全部任务"]')!;
const scopeFilter = () => container.querySelector<HTMLSelectElement>('select[aria-label="切换任务分类"]')!;
const selectScope = (value: string) =>
  renderUpdates(() => {
    const field = scopeFilter();
    field.value = value;
    expect(field.value).toBe(value);
    field.dispatchEvent(new Event('change', { bubbles: true }));
  });
const typeFilter = () => container.querySelector<HTMLSelectElement>('select[aria-label="筛选任务类型"]')!;
const selectType = (value: string) =>
  renderUpdates(() => {
    const field = typeFilter();
    field.value = value;
    expect(field.value).toBe(value);
    field.dispatchEvent(new Event('change', { bubbles: true }));
  });
const visibleIds = () => Array.from(container.querySelectorAll<HTMLElement>('.ag-task'), (t) => t.dataset.task);
const search = async (text: string) =>
  renderUpdates(() => {
    const field = searchField();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, text);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
const checkTask = (): ReviewItem => ({
  ...createItem('review'),
  state: 'check',
  channel: 'launch-updates',
  editor: { summary: '产品发布计划', focus: '请确认发布日是周几。', evidence: [], findings: [] },
  warnings: ['核对日期'],
});
beforeEach(async () => {
  // Flush query notifications inside act, independent of CI timer granularity.
  notifyManager.setScheduler(queueMicrotask);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  items = [createItem('a'), createItem('b')];
  vi.spyOn(apiClient, 'get').mockImplementation(async (path) =>
    path === '/review' ? board() : items.find((i) => path.endsWith('/' + i.id)),
  );
  vi.spyOn(apiClient, 'post').mockImplementation(async (path, body) => {
    const change = body as { op: string; version: string; instruction?: string };
    const current = items.find((i) => path.endsWith('/' + i.id))!;
    expect(current.version).toBe(change.version);
    const updated: ReviewItem = {
      ...current,
      version: String(+current.version + 1),
      state: change.op === 'copy' ? 'done' : 'ready',
    };
    if (change.op === 'rewrite') {
      updated.revising = true;
      updated.revisionRequest = change.instruction;
    }
    if (change.op === 'dismiss_revision' || change.op === 'accept_revision') {
      if (change.op === 'accept_revision') {
        updated.body = current.revision!.body;
        updated.title = current.revision!.title;
        updated.canUndoRevision = true;
      }
      updated.revising = false;
      updated.hasRevision = false;
      updated.revision = undefined;
    }
    items = items.map((i) => (i.id === updated.id ? updated : i));
    return updated;
  });
  client = new QueryClient();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  router = createMemoryRouter([
    { path: '/', element: <ReviewDesk /> },
    { path: '/workbench', element: <ReviewDesk /> },
    { path: '/articles/:id', element: <DeskReturn /> },
    { path: '/media', element: <DeskReturn /> },
  ]);
  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
  );
  await waitForButton('标题 a');
});
afterEach(async () => {
  await act(async () => root.unmount());
  client.clear();
  notifyManager.setScheduler(defaultScheduler);
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  Reflect.deleteProperty(navigator, 'clipboard');
});

it('starts on a grouped agenda without requesting or copying a draft in the background', async () => {
  items = [
    items[0],
    checkTask(),
    { ...createItem('paused'), state: 'check', blocked: true },
    { ...createItem('busy'), state: 'working', progress: '已完成 2/4' },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.querySelector('.ag-head h1')?.textContent).toBe('我的待办');
  expect(container.querySelectorAll('.ag-task')).toHaveLength(2);
  expect(btn('标题 paused')).toBeFalsy();
  expect(btn('标题 busy')).toBeFalsy();
  for (const group of ['审核并复制', '需要你决定', '暂缓处理', 'AI 处理中']) {
    expect(container.textContent).toContain(group);
  }
  expect(container.textContent).toContain('请确认发布日是周几');
  expect(container.querySelector('.headline')).toBeNull();
  await renderUpdates(() =>
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true })),
  );
  expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).toEqual(['/review']);
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(writeText).not.toHaveBeenCalled();
});

it('surfaces a decision before a long ready queue without repeating the filters in a rail', async () => {
  items = [
    ...Array.from({ length: 20 }, (_, i) => createItem('ready-' + i)),
    checkTask(),
    { ...createItem('pause'), blocked: true },
    { ...createItem('choice'), hasRevision: true },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.querySelector('.ag-rail')).toBeNull();
  expect(container.querySelectorAll('[aria-label="筛选任务类型"]')).toHaveLength(1);
  expect(visibleIds().slice(0, 3)).toEqual(['review', 'choice', 'ready-0']);
  expect(container.querySelector('.ag-task')?.textContent).toContain('请确认发布日是周几');
  expect(container.querySelector('.ag-block[data-group="ready"] h2')?.textContent).toContain('20');
  await selectScope('check');
  expect(visibleIds()).toEqual(['review']);
  expect(scopeFilter().selectedOptions[0].textContent).toContain('需要你决定');
  expect(scopeFilter().querySelector('option[value="mine"]')?.textContent).toContain('22');
  await selectScope('all');
  expect(container.querySelectorAll('.ag-task')).toHaveLength(23);
  expect(btn('标题 pause')).toBeTruthy();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('starts a finals-only batch and returns to outstanding decisions without opening or copying them', async () => {
  items = [createItem('a'), checkTask(), { ...createItem('choice'), hasRevision: true }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => btn('开始审核').click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.sidebar')?.textContent).not.toContain('标题 review');
  await renderUpdates(() => btn('确认并复制').click());
  await vi.waitFor(() => expect(searchField()).toBeTruthy());
  expect(visibleIds()).toEqual(['review', 'choice']);
  expect(btn('开始审核')).toBeFalsy();
  expect(writeText.mock.calls).toEqual([['译文 a']]);
  expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('/review/review');
});

it('skips a final that needs a decision after polling while reviewing the current one', async () => {
  items = [createItem('a'), createItem('b'), createItem('c')];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => btn('开始审核').click());
  await waitForButton('确认并复制');
  items[1] = { ...checkTask(), id: 'b', version: '2' };
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => btn('确认并复制').click());
  await waitForButton('标题 c');
  await vi.waitFor(() => expect(container.querySelector('.headline')?.textContent).toContain('标题 c'));
  expect(writeText.mock.calls).toEqual([['译文 a']]);
  expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('/review/b');
});

it('groups like tasks within a review stage and counts each type across the visible stages', async () => {
  items = [
    { ...createItem('a'), taskType: '转发配文', updated: 3 },
    { ...createItem('b'), taskType: '图文帖', updated: 2 },
    { ...createItem('c'), taskType: '转发配文', updated: 1 },
    { ...checkTask(), taskType: '转发配文' },
    { ...createItem('paused'), taskType: '转发配文', blocked: true },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  const ready = container.querySelector('.ag-block[data-group="ready"]')!;
  expect(ready.textContent).toContain('转发配文');
  expect(ready.textContent).toContain('图文帖');
  expect(visibleIds().indexOf('c') - visibleIds().indexOf('a')).toBe(1);
  const countLabel = () => typeFilter().querySelector('option[value="转发配文"]')?.textContent;
  expect(countLabel()).toContain('3');
  await selectType('转发配文');
  expect(visibleIds()).toEqual(['review', 'a', 'c']);
  for (const [value, count] of [['mine', 3], ['ready', 2], ['all', 4]]) {
    expect(scopeFilter().querySelector(`option[value="${value}"]`)?.textContent).toContain(String(count));
  }
  expect(container.querySelector('.ag-block[data-group="check"]')?.textContent).toContain('标题 review');
  await selectType('');
  await selectScope('all');
  expect(countLabel()).toContain('4');
  await selectType('转发配文');
  expect(visibleIds()).toEqual(['review', 'a', 'c', 'paused']);
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('combines task type with direct mentions and searches by type, including legacy kinds', async () => {
  items = [
    { ...createItem('a'), taskType: '回复文案', direct: true },
    { ...createItem('b'), taskType: '回复文案' },
    { ...createItem('c'), kind: '文章', direct: true },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await selectType('回复文案');
  expect(visibleIds()).toEqual(['a', 'b']);
  await renderUpdates(() => btn('提到我').click());
  expect(visibleIds()).toEqual(['a']);
  await renderUpdates(() => btn('提到我').click());
  await selectType('文章');
  expect(visibleIds()).toEqual(['c']);
  await selectType('');
  await search('回复文案');
  expect(visibleIds()).toEqual(['a', 'b']);
  expect(writeText).not.toHaveBeenCalled();
});

it('keeps a typed review batch on return and never copies or opens a different type', async () => {
  items = [
    { ...createItem('a'), taskType: '图文帖', updated: 3 },
    { ...createItem('b'), taskType: '回复文案', updated: 2 },
    { ...createItem('c'), taskType: '图文帖', updated: 1 },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await selectType('图文帖');
  await renderUpdates(() => btn('开始审核').click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.headline')?.textContent).toContain('标题 a');
  await renderUpdates(() => btn('确认并复制').click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.headline')?.textContent).toContain('标题 c');
  await renderUpdates(() => btn('返回列表').click());
  expect(typeFilter().value).toBe('图文帖');
  expect(visibleIds()).toEqual(['c']);
  await openTask('标题 c');
  await renderUpdates(() => btn('确认并复制').click());
  await vi.waitFor(() => expect(searchField()).toBeTruthy());
  expect(container.querySelector('.headline')).toBeNull();
  expect(writeText.mock.calls).toEqual([['译文 a'], ['译文 c']]);
  expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('/review/b');
  expect(items.find((i) => i.id === 'b')?.state).toBe('ready');
});

it('shows an empty inbox while work is in progress and searches outside it on demand', async () => {
  items = [{ ...createItem('busy'), state: 'working' }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.querySelector('.ag-list h2')?.textContent).toBe('暂时没有待办');
  expect(btn('开始审核')).toBeFalsy();
  expect(btn('标题 busy')).toBeFalsy();
  await search('busy');
  expect(btn('标题 busy')).toBeTruthy();
  await renderUpdates(() => container.querySelector<HTMLButtonElement>('[aria-label="清空搜索"]')!.click());
  expect(btn('标题 busy')).toBeFalsy();
  await renderUpdates(() => btn('查看全部任务').click());
  expect(btn('标题 busy')).toBeTruthy();
});

it('returns to the selected category when clearing a global search and cancels its extra filters', async () => {
  items = [
    ...items,
    { ...createItem('paused'), state: 'check', blocked: true, direct: true },
    { ...createItem('copied'), state: 'done', copied_at: 42 },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await selectScope('ready');
  await search('标题');
  expect(container.querySelectorAll('.ag-task')).toHaveLength(4);
  await renderUpdates(() => btn('提到我').click());
  expect(container.querySelectorAll('.ag-task')).toHaveLength(1);
  expect(btn('标题 paused')).toBeTruthy();
  await renderUpdates(() =>
    searchField().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })),
  );
  expect(container.querySelector('.ag-head h1')?.textContent).toBe('审核并复制');
  expect(container.querySelectorAll('.ag-task')).toHaveLength(2);
  expect(btn('提到我').getAttribute('aria-pressed')).toBe('false');
  await selectScope('done');
  expect(btn('标题 copied')).toBeTruthy();
  expect(btn('开始审核')).toBeFalsy();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('moves completed AI work into the inbox without requiring another filter choice', async () => {
  items = [{ ...createItem('pending'), proof: { status: 'pending', note: '校对中' } }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(btn('标题 pending')).toBeFalsy();
  items = [{ ...items[0], version: '2', proof: { status: 'verified', note: '已校对' } }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(btn('标题 pending')).toBeTruthy();
  expect(container.querySelector('.ag-block[data-group="ready"] h2')?.textContent).toContain('1');
  await renderUpdates(() => btn('开始审核').click());
  await waitForButton('确认并复制');
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(writeText).not.toHaveBeenCalled();
});

it('finds tasks across groups, opens the selected one and preserves the search on return', async () => {
  items = [items[0], checkTask()];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  for (const query of ['标题 review', 'launch-updates', '产品发布计划', '发布日是周几']) {
    await search(query);
    expect(btn('标题 review')).toBeTruthy();
    expect(btn('标题 a')).toBeFalsy();
  }
  await openTask('标题 review', '已核对，保留此稿');
  expect(btn('确认并复制')).toBeFalsy();
  await renderUpdates(() => btn('返回列表').click());
  expect(searchField().value).toBe('发布日是周几');
  expect(btn('标题 review')).toBeTruthy();
  expect(btn('标题 a')).toBeFalsy();
  await search('');
  expect(btn('标题 a')).toBeTruthy();
  await renderUpdates(() =>
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true })),
  );
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(writeText).not.toHaveBeenCalled();
});

it('skips paused drafts and active AI jobs when advancing after a copy', async () => {
  items = [
    items[0],
    { ...createItem('paused'), state: 'check', blocked: true },
    { ...createItem('busy'), state: 'working' },
    { ...createItem('rewriting'), revising: true },
    checkTask(),
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await openTask();
  await renderUpdates(() => btn('确认并复制').click());
  await waitForButton('已核对，保留此稿');
  expect(container.querySelector('.headline')?.textContent).toContain('标题 review');
  expect(writeText).toHaveBeenCalledExactlyOnceWith('译文 a');
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

it('opens the next translation and undoes only the recorded copy', async () => {
  await openTask();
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
  await openTask();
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

it('never treats a historical backfill timestamp as proof that new Slack messages are current', async () => {
  await openTask();
  const show = (recent_sync: number, recent_delayed: boolean) => renderUpdates(() =>
    client.setQueryData(boardKey, { ...board(), sync: { ...board().sync, last_sync: 50, recent_sync, recent_delayed } }));
  await show(0, false);
  expect(btn('等待同步')).toBeTruthy();
  await show(200, true);
  expect(btn('Slack 同步延迟')).toBeTruthy();
  expect(btn('Slack 已同步')).toBeFalsy();
  await renderUpdates(() => btn('Slack 同步延迟').click());
  expect(container.textContent).toContain('最近检查新消息');
  expect(container.textContent).toContain('最近补齐历史');
  expect(container.textContent).toContain('后台会自动重试');
  await show(900, false);
  expect(btn('Slack 已同步')).toBeTruthy();
  expect(container.textContent).not.toContain('后台会自动重试');
});

it('reports missing Slack replies even during successful polling and shows legacy gaps', async () => {
  await openTask();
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
  await openTask();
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

it('opens the cited message and uses the summary from a fresh list without replacing the article', async () => {
  await openTask();
  items = [
    {
      ...items[0],
      version: '2',
      thread: [
        { who: 'A', time: 1, text: '旧稿' },
        { who: 'B', time: 2, text: '请改为五月' },
      ],
    },
    items[1],
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => {});
  items = [
    { ...items[0], editor: { summary: '按更正将时间改为五月。', focus: '', evidence: [1], findings: [] } },
    items[1],
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.textContent).toContain('按更正将时间改为五月。');
  await renderUpdates(() => container.querySelector<HTMLButtonElement>('.evidence')!.click());
  expect(container.querySelector('dialog .msg.cited')?.textContent).toContain('请改为五月');
});

it('requests a rewrite, navigates while it runs, and only edits after explicit acceptance', async () => {
  await openTask();
  const input = container.querySelector<HTMLInputElement>('input[aria-label="改稿要求"]')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '改成中文标点');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await renderUpdates(() =>
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })),
  );
  expect(apiClient.post).toHaveBeenCalledWith(
    '/review/a',
    { op: 'rewrite', instruction: '改成中文标点', version: '1' },
    expect.anything(),
  );
  expect(items[0].body).toBe('译文 a');
  await renderUpdates(() => btn('先看下一篇').click());
  await renderUpdates(() => {});
  expect(container.querySelector('.headline')?.textContent).toContain('标题 b');
  items = [
    {
      ...items[0],
      version: '3',
      revising: false,
      hasRevision: true,
      revision: { title: '新标题', body: '译文甲。', note: '改了标点', warnings: [] },
    },
    items[1],
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await renderUpdates(() => btn('标题 a').click());
  await renderUpdates(() => {});
  expect(container.querySelector('ins')?.textContent).toBeTruthy();
  expect(items[0].body).toBe('译文 a');
  expect(btn('确认并复制')).toBeFalsy();
  await renderUpdates(() =>
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true })),
  );
  expect(writeText).not.toHaveBeenCalled();
  await renderUpdates(() => btn('采用改稿').click());
  expect(items[0].body).toBe('译文甲。');
  expect(btn('撤销改稿')).toBeTruthy();
});

it('can cancel generation and keep the saved version', async () => {
  await openTask();
  await renderUpdates(() => btn('更简练').click());
  expect(items[0].revisionRequest).toBeTruthy();
  const cancel = await waitForButton('取消改稿');
  await renderUpdates(() => cancel.click());
  await waitForButton('确认并复制');
  expect(items[0].revising).toBe(false);
  expect(items[0].body).toBe('译文 a');
  expect(writeText).not.toHaveBeenCalled();
});

it('finishes the selected search instead of opening an unrelated translation', async () => {
  await search('标题 a');
  await openTask();
  await renderUpdates(() => btn('确认并复制').click());
  await waitForButton('标题 a');
  expect(searchField().value).toBe('标题 a');
  expect(container.querySelector('.headline')).toBeNull();
  expect(writeText).toHaveBeenCalledExactlyOnceWith('译文 a');
  expect(apiClient.get).not.toHaveBeenCalledWith('/review/b', expect.anything());
});

it('blocks approval, rewrite, editing and keyboard copy during automatic proofing', async () => {
  items = [{ ...items[0], proof: { status: 'pending', note: '正在比对原文' } }, items[1]];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await selectScope('working');
  expect(container.querySelector('.ag-block[data-group="working"]')?.textContent).toContain('标题 a');
  await openTask('标题 a', '刷新状态');
  expect(container.textContent).toContain('自动校对中');
  expect(btn('编辑')).toBeFalsy();
  expect(btn('确认并复制')).toBeFalsy();
  expect(btn('已核对，保留此稿')).toBeFalsy();
  expect(container.querySelector('input[aria-label="改稿要求"]')).toBeNull();
  await renderUpdates(() =>
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true })),
  );
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(writeText).not.toHaveBeenCalled();
});

it('can retry a failed proof without marking it as a decision or approval', async () => {
  items = [{ ...items[0], state: 'check', proof: { status: 'error', note: '校对超时，原稿已保留。' } }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.querySelector('.ag-block[data-group="check"]')).toBeNull();
  expect(container.querySelector('.ag-start')).toBeNull();
  await renderUpdates(() => btn('处理异常').click());
  await openTask('标题 a', '重新校对');
  expect(btn('已核对，保留此稿')).toBeFalsy();
  await renderUpdates(() => btn('重新校对').click());
  expect(apiClient.post).toHaveBeenCalledWith(
    '/review/a',
    { op: 'retry_proof', version: '1' },
    expect.anything(),
  );
  expect(writeText).not.toHaveBeenCalled();
});

it('shows a specific decision and sends a selected option only as a revision request', async () => {
  items = [
    {
      ...items[0],
      state: 'check',
      proof: {
        status: 'decision',
        note: '两个同事给出不同的日期。',
        question: '活动定在哪天？',
        options: ['采用周一', '采用周二'],
      },
    },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.textContent).toContain('活动定在哪天？');
  await openTask('标题 a', '已核对，保留此稿');
  expect(container.textContent).toContain('采用周一');
  expect(btn('确认并复制')).toBeFalsy();
  await renderUpdates(() => btn('采用周二').click());
  expect(apiClient.post).toHaveBeenCalledWith(
    '/review/a',
    expect.objectContaining({ op: 'rewrite', instruction: expect.stringContaining('采用周二') }),
    expect.anything(),
  );
  expect(items[0].body).toBe('译文 a');
  expect(writeText).not.toHaveBeenCalled();
});

it.each([
  [true, '已自动修正'],
  [false, '已校对'],
] as const)('puts the article summary before long proof notes (%s)', async (canUndo, label) => {
  const note = '已复核原文数字及原帖链接。'.repeat(6);
  const summary = '新型电池有望延长续航时间。';
  items = [
    {
      ...items[0],
      editor: { summary, focus: '', findings: [], evidence: [] },
      proof: { status: 'verified', note, canUndo, changes: ['检查产品型号'] },
    },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.querySelector('.ag-prompt')?.textContent).toBe(label + summary);
  expect(container.textContent).not.toContain(note);
  await openTask();
  const info = container.querySelector('.editor-note')!;
  expect(container.querySelector('.story')!.compareDocumentPosition(info) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(info.textContent).toContain(label + summary);
  expect(info.textContent).not.toContain(note);
  await renderUpdates(() => btn('细节').click());
  expect(info.textContent).toContain(note);
  expect(info.textContent).toContain('检查产品型号');
  expect(info.textContent?.split(summary)).toHaveLength(2);
});

it('keeps a reversible proof history and omits obsolete editor warnings from the final', async () => {
  items = [
    {
      ...items[0],
      editor: { summary: '旧摘要', focus: '请核对百分比', findings: ['旧提醒'], evidence: [0] },
      warnings: ['旧提示'],
      thread: [{ who: 'A', time: 1, text: '最新消息' }],
      proof: {
        status: 'verified',
        note: '金额已按原文修正',
        changes: ['单价从 9 元改为 10 元'],
        canUndo: true,
      },
      beforeProof: { title: '校对前标题', body: '校对前译文' },
    },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(container.textContent).toContain('金额已按原文修正');
  expect(container.textContent).not.toContain('请核对百分比');
  await openTask();
  expect(container.querySelector('.evidence')).toBeTruthy();
  expect(container.textContent).not.toContain('旧提醒');
  expect(container.textContent).not.toContain('旧提示');
  await renderUpdates(() => btn('润色记录').click());
  expect(container.textContent).toContain('校对前译文');
  expect(container.textContent).toContain('单价从 9 元改为 10 元');
  expect(container.querySelector('.proof-history del')).toBeTruthy();
  expect(container.querySelector('.proof-history ins')).toBeTruthy();
  vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  await renderUpdates(() => btn('还原校对前稿件').click());
  expect(apiClient.post).not.toHaveBeenCalled();
  await renderUpdates(() => btn('还原校对前稿件').click());
  expect(apiClient.post).toHaveBeenCalledWith(
    '/review/a',
    { op: 'undo_proof', version: '1' },
    expect.anything(),
  );
  expect(writeText).not.toHaveBeenCalled();
});

it('shows work types first, separates waiting work and never sends or mixes follow-ups into reviews', async () => {
  const message = {
    id: 'direct', version: '1', author: 'Ava', conversation: 'Ava', state: 'open', kind: 'dm', title: '确认服务号',
    postedAt: 102, url: '/slack?tc=D1&t=1', note: '问你是否管理这个账号', draft: 'Do you mean this account?',
  };
  items = [
    { ...createItem('graphic'), taskType: '图文帖', completeOnly: true, direct: true },
    { ...createItem('movie'), taskType: '视频配文', completeOnly: true },
    { ...createItem('past'), taskType: '长文翻译', historyOnly: true, completeOnly: true },
  ];
  const snapshot = {
    ...board(), monthly: { status: 'preparing', period: '2026-12', due: '2027-01-01', missing: [] },
    followups: [message,
      { ...message, id: 'ask', kind: 'channel', title: '核实链接', direct: true },
      { ...message, id: 'clip', kind: 'media', title: '等待剪辑', state: 'waiting', draft: '' },
      { ...message, id: 'sound', kind: 'asset', title: '试听旁白', reviewId: 'movie' },
    ],
  };
  await renderUpdates(() => client.setQueryData(boardKey, snapshot));
  const workMenu = () => container.querySelector('[aria-label="按工作类型筛选"]')!;
  expect(workMenu().textContent).toMatch(/私信回复.*频道回复.*帖子翻译.*长文翻译.*音视频.*月报.*其他跟进/);
  expect(container.querySelector('.ag-heading > span')?.textContent).toBe('4');
  expect(container.querySelector('[data-task="movie"]')?.textContent).toContain('试听旁白');
  expect(container.querySelector('.ag-list')?.textContent).not.toContain('标题 past');
  await renderUpdates(() => btn('长文翻译').click());
  expect(container.textContent).toContain('暂无长文翻译任务');
  expect(visibleIds()).toEqual([]);
  await renderUpdates(() => btn('音视频').click());
  expect(visibleIds()).toEqual(['movie']);
  expect(container.textContent).toContain('等待剪辑');
  expect(container.textContent).toContain('等素材');
  await renderUpdates(() => btn('私信回复').click());
  expect(container.textContent).not.toContain('核实链接');
  expect(container.querySelector('.ag-start')).toBeNull();
  vi.mocked(apiClient.get).mockResolvedValueOnce({ text: 'Is this yours?', images: ['F1234567'] }).mockResolvedValueOnce(snapshot);
  await renderUpdates(() => btn('查看草稿').click());
  await vi.waitFor(() => expect(container.querySelector('.wk-evidence img')?.getAttribute('src')).toBe('/api/slack-inbox/files/F1234567'));
  expect(container.querySelector('.wk-evidence')?.textContent).toContain('Is this yours?');
  await renderUpdates(() => btn('复制回复').click());
  expect(writeText.mock.calls).toEqual([[message.draft]]);
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(container.querySelector('.wk-actions a')?.getAttribute('href')).toBe('/slack?tc=D1&t=1');
  vi.mocked(apiClient.post).mockResolvedValueOnce({ ...message, version: '2', state: 'done' });
  await renderUpdates(() => btn('标为已处理').click());
  await vi.waitFor(() => expect(container.textContent).toContain('暂无私信回复任务'));
  expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(
    '/review/followups/direct', { version: '1', done: true }, expect.anything(),
  );
  await renderUpdates(() => btn('已处理的跟进').click());
  expect(btn('恢复待办')).toBeTruthy();
});

it('groups work by deliverable, shows the next action and treats a mention only as context', async () => {
  const draft = (id: string, taskType: string) => ({
    ...createItem(id),
    completeOnly: true,
    selection: 'Slack 讨论已同步，原稿齐全',
    excerpt: '已翻译的正文',
    taskType,
  });
  items = [
    { ...draft('video', '视频配文'), platform: '小红书', direct: true, updated: 5 },
    { ...draft('graphic', '图文帖'), direct: true, updated: 4 },
    { ...draft('quote', '转发配文'), missingFiles: 2, slack_url: '/slack?tc=C1&t=1', updated: 2 },
    { ...draft('graphic2', '图文帖'), updated: 1 },
    { ...draft('dm', '私信回复'), privateMessage: true },
    { ...draft('article', '长文翻译'), privateMessage: true },
    draft('comment', '回复文案'),
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  const headings = Array.from(container.querySelectorAll('.ag-subgroup h3'), h => h.textContent);
  expect(container.querySelector('.ag-section-head')?.textContent).toContain('已译好，待审核和复制');
  expect(headings.join(' ')).toContain('音视频配文');
  expect(headings.join(' ')).toContain('帖子翻译');
  expect(headings.join(' ')).not.toMatch(/提到我|Slack 帖子/);
  const row = (id: string) => container.querySelector('[data-task="' + id + '"]')!;
  expect(row('video').textContent).toMatch(/审核视频配文.*小红书.*@我/);
  expect(row('video').textContent).not.toContain('私信');
  expect(row('graphic').textContent).toContain('审核图文帖');
  expect(row('quote')).toBeNull();
  expect(row('article').textContent).toContain('审核长文译稿');
  expect(row('article').textContent).not.toContain('私信回复');
  expect(row('dm').textContent).toContain('审核私信回复');
  expect(row('comment').textContent).not.toContain('私信');
  await selectScope('paused');
  expect(row('quote').textContent).toContain('转发配文');
  expect(row('quote').textContent).toContain('等待 Slack 补齐 2 个附件');
  expect(row('quote').querySelector('a')?.getAttribute('href')).toBe('/slack?tc=C1&t=1');
  expect(row('quote').textContent).toContain('2 个附件不可用');
  await selectScope('mine');
  await renderUpdates(() => btn('提到我').click());
  expect(visibleIds()).toEqual(['video', 'graphic']);
  await openTask('标题 video');
  expect(container.querySelector('.read')?.textContent).toContain('审核视频配文');
  expect(writeText).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('starts only the selected work family and advances in visible order', async () => {
  const job = { selection: '已同步', completeOnly: true };
  items = [
    { ...createItem('clip'), ...job, taskType: '视频配文', direct: true },
    { ...createItem('photo'), ...job, taskType: '图文帖', direct: true },
    { ...createItem('share'), ...job, taskType: '转发配文', updated: 3 },
    { ...createItem('photo2'), ...job, taskType: '图文帖', updated: 2 },
    { ...createItem('old'), ...job, taskType: '转发配文', historyOnly: true, direct: true },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(visibleIds()).toEqual(['clip', 'photo', 'photo2', 'share']);
  await renderUpdates(() => btn('帖子翻译').click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.sidebar')?.textContent).not.toMatch(/标题 clip|标题 old/);
  await renderUpdates(() => btn('确认并复制').click());
  await vi.waitFor(() => expect(container.querySelector('.headline')?.textContent).toContain('标题 photo2'));
  expect(writeText.mock.calls).toEqual([['译文 photo']]);
});

it('shows the specific unresolved question with its deliverable even before opening', async () => {
  items = [{ ...checkTask(), taskType: '长文翻译', proof: {
    status: 'decision', question: '英文缩写保留吗？', note: '正文已校对。',
  } }];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  const row = container.querySelector('.ag-task')!;
  expect(row.textContent).toContain('长文翻译');
  expect(row.textContent).toContain('英文缩写保留吗？');
  expect(row.textContent).not.toContain('审核长文译稿');
});

it('keeps complete archived copy accessible without mixing it into the current review', async () => {
  items = items.map((row, i) => ({
    ...row,
    completeOnly: true,
    historyOnly: i === 1,
    selection: 'Slack 讨论已同步，原稿齐全',
    excerpt: '终稿正文节选',
  }));
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  expect(visibleIds()).toEqual(['a']);
  expect(container.textContent).toContain('终稿正文节选');
  await renderUpdates(() => btn('历史稿件').click());
  expect(visibleIds()).toEqual(['b']);
  await renderUpdates(() => btn('返回待办').click());
  await openTask('标题 a', '暂不发');
  await renderUpdates(() => btn('暂不发').click());
  expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(
    '/review/a', { op: 'ignore', version: '1' }, expect.anything(),
  );
  expect(writeText).not.toHaveBeenCalled();
  expect(container.textContent).not.toContain('标题 b');
});

it.each([
  ['从待办收起', 'ignore'],
  ['保留稿件，进入审核', 'resolve'],
])('handles a withdrawal question locally via %s', async (label, op) => {
  items = [
    {
      ...items[0],
      state: 'check',
      proof: {
        status: 'decision',
        note: '对正文事实有分歧。',
        question: '作者提出撤稿，是否保留？',
        options: ['撤稿作废本条', '保留当前中文稿'],
      },
    },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, board()));
  await openTask('标题 a', label);
  expect(container.textContent).toContain('不更改 Slack');
  expect(btn('按此改稿')).toBeFalsy();
  await renderUpdates(() => btn(label).click());
  expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(
    '/review/a',
    { op, version: '1' },
    expect.anything(),
  );
  expect(writeText).not.toHaveBeenCalled();
});

it('offers a retry without a second workbench while the review list is unavailable', async () => {
  vi.mocked(apiClient.get).mockRejectedValue(new Error('服务暂时不可用'));
  await act(async () => { await client.resetQueries({ queryKey: boardKey }); });
  await waitForButton('重试');
  expect(container.textContent).toContain('暂时无法读取译文列表');
  expect(container.querySelector('a[href*="classic"]')).toBeNull();
});

it('opens only the paused project tied to the selected Slack thread', async () => {
  const reason = '原讨论要求暂停或取消，请核对后在旧工作台解除暂停';
  items = [
    {
      ...createItem('paused'),
      state: 'check',
      blocked: true,
      reason,
      warnings: [reason],
      slack_url: '/slack?tc=C1&t=10.0',
    },
  ];
  vi.mocked(apiClient.get).mockImplementation(async (path) => {
    if (path === '/leaf')
      return {
        projects: {
          first: { id: 'first', title: '同一讨论', hold: {}, threads: [['C1', '10.0']] },
          other: { id: 'other', title: '其他讨论', hold: {}, threads: [['C2', '10.0']] },
        },
      };
    return path === '/review' ? board() : items[0];
  });
  await act(async () => { await client.refetchQueries({ queryKey: boardKey }); });
  await selectScope('paused');
  expect(container.textContent).not.toContain('旧工作台');
  await openTask('标题 paused', '刷新状态');
  await vi.waitFor(() => expect(container.querySelector('a[href="/workbench?p=first"]')).toBeTruthy());
  expect(container.querySelector('a[href="/workbench?p=other"]')).toBeNull();
  expect(container.textContent).not.toContain('旧工作台');
  expect(btn('确认并复制')).toBeFalsy();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('offers processing, copied and shelved records separately without inflating my task count', async () => {
  items = [
    createItem('post'), { ...createItem('working'), state: 'working' },
    { ...createItem('copied'), state: 'done' }, { ...createItem('later'), state: 'ignored', shelved: true },
  ];
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [] }));
  expect(container.querySelector('.ag-heading > span')?.textContent).toBe('1');
  for (const [label, id] of [['处理中', 'working'], ['已复制', 'copied'], ['已收起', 'later']]) {
    await renderUpdates(() => container.querySelectorAll<HTMLButtonElement>('.wk-menu button')
      .forEach(b => { if (b.textContent?.includes(label)) b.click(); }));
    expect(visibleIds()).toEqual([id]);
    await renderUpdates(() => btn('返回待办').click());
  }
});

it('reviews a final inline, uses only its source assets and rechecks before recording the copy', async () => {
  items = [{ ...createItem('inline'), completeOnly: true, platform: '小红书', materials: {
    quote: 'https://x.com/user/status/123',
    files: [{ id: 'F1234567', name: 'chart.png', kind: 'image', size: 231 }],
  } }];
  vi.mocked(apiClient.get).mockImplementation(async path => path === '/review' ? { ...board(), followups: [] } : items[0]);
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [] }));
  await renderUpdates(() => btn('标题 inline').click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.qv-final')?.textContent).toContain('译文 inline');
  expect(container.querySelector('.dashboard')).toBeNull();
  expect(container.querySelector('[href="https://x.com/user/status/123"]')).toBeTruthy();
  expect(container.querySelector('a[download]')?.getAttribute('href')).toContain('/files/F1234567?download=true');
  await renderUpdates(() => btn('复制标题').click());
  expect(writeText).toHaveBeenLastCalledWith('标题 inline');
  expect(apiClient.post).not.toHaveBeenCalled();
  await renderUpdates(() => btn('确认并复制').click());
  expect(writeText).toHaveBeenLastCalledWith('译文 inline');
  expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(
    '/review/inline', { op: 'copy', version: '1' }, expect.anything(),
  );
  expect(container.querySelector('.qv-final')).toBeNull();
  expect(container.querySelector('.wk-site')?.getAttribute('href')).toBe('https://creator.xiaohongshu.com/');
  await renderUpdates(() => btn('查看刚复制').click());
  await waitForButton('再次复制');
  expect(container.querySelector('a[download]')).toBeTruthy();
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

it('never copies a replaced inline draft or auto-enters a new version', async () => {
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [] }));
  await renderUpdates(() => btn('标题 a').click());
  await waitForButton('确认并复制');
  items = items.map(row => ({ ...row, version: 'edited', body: '新版本' }));
  await renderUpdates(() => btn('确认并复制').click());
  expect(writeText).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('edits a reply in place, keeps it through a filter change and only drafts English on request', async () => {
  const message = {
    id: 'dm42', version: '1', author: 'Ava', conversation: 'Ava', state: 'open', kind: 'dm',
    title: '日期', postedAt: 100, url: '/slack?c=D1', note: 'Which day?', draft: 'Friday',
  };
  const snapshot = { ...board(), followups: [message] };
  vi.mocked(apiClient.get).mockResolvedValue(snapshot);
  await renderUpdates(() => client.setQueryData(boardKey, snapshot));
  await renderUpdates(() => btn('查看草稿').click());
  const field = () => container.querySelector<HTMLTextAreaElement>('textarea[aria-label="回复草稿"]')!;
  await renderUpdates(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), '周六');
    field().dispatchEvent(new Event('input', { bubbles: true }));
  });
  await renderUpdates(() => btn('帖子翻译').click());
  await renderUpdates(() => btn('私信回复').click());
  await renderUpdates(() => btn('查看草稿').click());
  expect(field().value).toBe('周六');
  expect(apiClient.post).not.toHaveBeenCalled();
  vi.mocked(apiClient.post).mockResolvedValueOnce({ versions: [{ english: 'Saturday', version: 'A' }] });
  await renderUpdates(() => btn('转成英文').click());
  expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(
    '/slack/compose', { content: '周六', conversation_history: [] }, expect.anything(),
  );
  await renderUpdates(() => btn('复制回复').click());
  expect(writeText).toHaveBeenCalledWith('Saturday');
  expect(btn('标为已处理')).toBeTruthy();
  await renderUpdates(() => btn('撤销改写').click());
  expect(field().value).toBe('周六');
  vi.mocked(apiClient.get).mockResolvedValueOnce({ ...snapshot, followups: [] });
  await renderUpdates(() => btn('复制回复').click());
  expect(writeText).toHaveBeenCalledTimes(1);
});

it('navigates finals using the selected batch, without intercepting search or edits', async () => {
  const key = (key: string) => renderUpdates(() => window.dispatchEvent(new KeyboardEvent('keydown', { key })));
  await key('/');
  expect(document.activeElement).toBe(searchField());
  await renderUpdates(() => searchField().blur());
  await openTask('标题 a');
  await key('j');
  await vi.waitFor(() => expect(container.querySelector('.headline')?.textContent).toContain('标题 b'));
  await key('k');
  await vi.waitFor(() => expect(container.querySelector('.headline')?.textContent).toContain('标题 a'));
  await key('Escape');
  expect(container.querySelector('.dashboard')).toBeNull();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('shows progress without a start button, then reviews a finished subtitle without posting', async () => {
  const file = { key: 'cut', kind: 'subtitle', label: 'clip.mp4', state: 'running', message: '字幕制作中' };
  const task = { id: 'clip', version: '1', kind: 'media', title: '制作视频字幕', note: 'source',
    author: 'A', conversation: 'B', state: 'open', url: '/slack?tc=C1&t=1', draft: '', postedAt: 99,
    production: [file], material: { channel_id: 'C1', thread_ts: '1', media: [{ kind: 'video', file_id: 'F1' }] } };
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [task] }));
  expect(container.querySelector('.ag-heading > span')?.textContent).toBe('2');
  expect(container.textContent).toContain('字幕制作中');
  expect(container.querySelector('.wk-material')).toBeNull();
  const ready = { ...file, message: '审核字幕', state: 'ready', project: 'p', job: 'j', files: ['中文.srt'] };
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [{ ...task, production: [ready] }] }));
  expect(container.querySelector('.ag-heading > span')?.textContent).toBe('3');
  vi.mocked(apiClient.get).mockResolvedValue({ text: '中文字幕内容', version: 'ready' });
  await renderUpdates(() => btn('审核字幕').click());
  await waitForButton('复制中文字幕');
  expect(container.querySelector('.wk-output a[download]')?.getAttribute('href')).toContain('/api/leaf/exports/p/j/');
  await renderUpdates(() => btn('复制中文字幕').click());
  expect(writeText).toHaveBeenCalledWith('中文字幕内容');
  expect(apiClient.post).not.toHaveBeenCalled();
});

const clip = {
  id: 'clip', version: '1', kind: 'media', title: '视频字幕 · A', note: '与配文共用指定素材',
  author: 'A', conversation: 'B', state: 'open', url: '/slack?tc=C1&t=1', draft: '', postedAt: 99,
  production: [{ key: 'cut', kind: 'subtitle', label: 'clip.mp4', state: 'ready', message: '审核字幕',
    project: 'project-42', job: 'job', files: ['中文.srt'] }],
};

it('keeps internal reminder lists in follow-ups and out of public post review', async () => {
  items = [createItem('post'), { ...createItem('roster'), taskType: '内部提醒', completeOnly: true }];
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [] }));
  expect(container.querySelector('.wk-menu [data-kind="post"] b')?.textContent).toBe('1');
  expect(container.querySelector('.wk-menu [data-kind="other"] b')?.textContent).toBe('1');
  expect(container.querySelector('[data-task="roster"]')?.textContent).toContain('内部');
  await renderUpdates(() => container.querySelector<HTMLButtonElement>('.ag-start')!.click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.sidebar')?.textContent).not.toContain('roster');
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('keeps individual refinement in its work family and a shared single-item link out of all batches', async () => {
  items = [createItem('p1'), createItem('p2'), { ...createItem('video'), taskType: '视频配文' }];
  const data = { ...board(), followups: [] };
  await renderUpdates(() => client.setQueryData(boardKey, data));
  await renderUpdates(() => container.querySelector<HTMLButtonElement>('[data-task="p1"] .qv-open')!.click());
  await waitForButton('确认并复制');
  expect(container.querySelector('.sidebar')?.textContent).toContain('标题 p2');
  expect(container.querySelector('.sidebar')?.textContent).not.toContain('标题 video');
  await act(async () => { await router.navigate('/?review=video'); });
  await waitForButton('确认并复制');
  expect(container.querySelector('.sidebar')?.textContent).not.toContain('标题 p1');
  await renderUpdates(() => btn('确认并复制').click());
  expect(searchField()).toBeTruthy();
  expect(writeText.mock.calls).toEqual([['译文 video']]);
});

it('uses scoped shortcuts, finds follow-up actions globally and restores the selected type', async () => {
  await renderUpdates(() => client.setQueryData(boardKey, { ...board(), followups: [clip] }));
  await renderUpdates(() => btn('长文翻译').click());
  expect(container.querySelector('a.wk-library')?.getAttribute('href')).toBe('/articles');
  await renderUpdates(() => btn('帖子翻译').click());
  await selectType('帖子');
  await search('clip.mp4');
  expect(btn('审核字幕')).toBeTruthy();
  await search('');
  expect(typeFilter().value).toBe('帖子');
  expect(visibleIds()).toEqual(['a', 'b']);
});
it('pairs only the exact caption and export, counts it once, and retains the independent subtitle after copy', async () => {
  items = ['a', 'b'].map(id => ({ ...createItem(id), title: 'A', taskType: '视频配文' }));
  const data = () => ({ ...board(), followups: [{ ...clip, reviewId: 'b' }] });
  vi.mocked(apiClient.get).mockImplementation(async path => path === '/review' ? data() : items[1]);
  await renderUpdates(() => client.setQueryData(boardKey, data()));
  await renderUpdates(() => btn('音视频').click());
  expect(container.querySelector('.ag-heading > span')?.textContent).toBe('2');
  expect(container.querySelector('.wk-menu [data-kind="media"] b')?.textContent).toBe('2');
  expect(container.querySelector('[data-task="a"] .wk-output')).toBeNull();
  expect(container.querySelector('[data-task="b"] a[download]')?.getAttribute('href')).toContain('project-42/job/');
  await renderUpdates(() => container.querySelector<HTMLButtonElement>('[data-task="b"] .ag-open')!.click());
  await waitForButton('确认并复制');
  await renderUpdates(() => btn('确认并复制').click());
  expect(btn('审核字幕')).toBeTruthy();
  expect(btn('查看已复制配文')).toBeTruthy();
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

it('opens an exact project, returns to its filtered row and restores scroll on browser back too', async () => {
  const snapshot = { ...board(), followups: [clip] };
  vi.mocked(apiClient.get).mockResolvedValue(snapshot);
  await renderUpdates(() => client.setQueryData(boardKey, snapshot));
  await renderUpdates(() => btn('音视频').click());
  expect(router.state.location.search).toContain('work=media');
  const list = () => container.querySelector<HTMLDivElement>('.ag-list')!;
  const project = () => container.querySelector<HTMLAnchorElement>('.wk-output a:not([download])')!;
  expect(project().getAttribute('href')).toBe('/media?p=project-42&job=job');
  list().scrollTop = 410;
  await renderUpdates(() => project().click());
  expect(router.state.location.pathname).toBe('/media');
  await renderUpdates(() => container.querySelector<HTMLAnchorElement>('a')!.click());
  expect(container.querySelector('h1')?.textContent).toBe('音视频');
  expect(list().scrollTop).toBe(410);
  await renderUpdates(() => project().click());
  await act(async () => { await router.navigate(-1); });
  expect(container.querySelector('.wk-menu [aria-pressed="true"]')?.textContent).toContain('音视频');
  expect(list().scrollTop).toBe(410);
  await search('clip.mp4');
  expect(router.state.location.search).not.toContain('clip');
  expect(btn('审核字幕')).toBeTruthy();
  await search('');
  expect(container.querySelector('h1')?.textContent).toBe('音视频');
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('supports browser back and forward from a scoped review and keeps search text out of links', async () => {
  await search('标题 b');
  await openTask('标题 b');
  expect(router.state.location.search).toMatch(/review=b/);
  expect(router.state.location.search).not.toContain(encodeURIComponent('标题'));
  await act(async () => { await router.navigate(-1); });
  expect(searchField().value).toBe('标题 b');
  expect(visibleIds()).toEqual(['b']);
  await act(async () => { await router.navigate(1); });
  await waitForButton('确认并复制');
  expect(container.querySelector('.headline')?.textContent).toContain('标题 b');
  expect(apiClient.post).not.toHaveBeenCalled();
});

it('puts the Slack reply destination next to the checked copy without marking it as answered', async () => {
  const permalink = 'https://team.slack.com/archives/D00000001/p1780000000000021';
  const dm = { id: 'dm', kind: 'dm', state: 'open', messageTs: '1780000000.000021', version: '1',
    author: 'Ava', conversation: 'Ava', url: '/slack?c=D00000001', permalink, title: '回复时间',
    draft: 'Is Friday good?', postedAt: 123, note: 'What day?' };
  const data = { ...board(), followups: [dm] };
  vi.mocked(apiClient.get).mockImplementation(async path => path === '/review' ? data : { text: 'What day?', images: [] });
  await renderUpdates(() => client.setQueryData(boardKey, data));
  expect(container.querySelector('.wk-actions a')?.getAttribute('href')).toBe(dm.url + '&at=' + dm.messageTs);
  await renderUpdates(() => btn('回复时间').click());
  expect(container.querySelector('.wk-reply a')).toBeNull();
  await renderUpdates(() => btn('复制回复').click());
  expect(container.querySelector('.wk-reply a')?.getAttribute('href')).toBe(permalink);
  expect(btn('标为已处理')).toBeTruthy();
  expect(apiClient.post).not.toHaveBeenCalled();
});


it('keeps the delivery reader on the same draft after copying, even when a post changes lanes', async () => {
  const data = { ...board(), workspace: {
    owner: 'account', articles: [], usage: {} as Record<string, unknown>,
    posts: { a: { titleStamp: 't1', bodyStamp: 'b1', mediaStamp: 'm1', imageCount: 0, origin: '手改稿',
      aliases: ['Old title'], screens: [] } },
  } };
  vi.mocked(apiClient.get).mockImplementation(async path => path === '/review' ? { ...data, items } :
    items.find(i => path === '/review/' + i.id));
  const old = vi.mocked(apiClient.post).getMockImplementation()!;
  const progress: Record<string, Record<string, unknown>> = {};
  vi.mocked(apiClient.post).mockImplementation(async (path, body, config) => {
    if (path !== '/review/usage') return old(path, body, config);
    const { key, step, stamp, platform } = body as Record<string, string>;
    (progress[platform] ??= {})[step] = { stamp, at: 1 };
    data.workspace.usage[key] = structuredClone(progress);
    return data.workspace.usage[key];
  });
  await act(async () => { client.setQueryData(boardKey, data); });
  await renderUpdates(() => btn('标题 a').click());
  await waitForButton('复制正文');
  await renderUpdates(() => btn('复制正文').click());
  expect(writeText).toHaveBeenCalledWith('译文 a');
  expect(container.querySelector('.dl-reader h2')?.textContent).toBe('标题 a');
  expect(progress.xhs.body).toMatchObject({ stamp: 'b1' });
  expect(progress.xhs.published).toBeUndefined();
  await renderUpdates(() => btn('复制标题').click());
  expect(writeText).toHaveBeenLastCalledWith('标题 a');
  expect(progress.xhs.title).toMatchObject({ stamp: 't1' });
  expect(container.querySelector('.dl-reader h2')?.textContent).toBe('标题 a');
  await renderUpdates(() => btn('下一项').click());
  await vi.waitFor(() => expect(container.querySelector('.dl-reader h2')?.textContent).toBe('标题 b'));
  await search('Old title');
  expect(container.querySelectorAll('.dl-row')).toHaveLength(1);
  expect(container.querySelector('.dl-row')?.textContent).toContain('标题 a');
});
