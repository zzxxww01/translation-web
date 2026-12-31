// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { apiClient } from '@/shared/api/client';
import { ReviewDesk } from './ReviewDesk';

const report = {
  period: '2026-12',
  due: '2027-01-01',
  today: '2027-01-01',
  current: '2026-12',
  version: 'A',
  dm: 'D123',
  slackUrl: 'https://team.slack.com/archives/D12345678',
  status: 'due',
  months: ['2026-12', '2026-11'],
  sent: ['2026-11'],
  values: {},
  base: { x: 13977, w: 4865 },
  missing: ['小红书粉丝总数', '公众号粉丝总数'],
  body: 'Verified highlights only.',
  quick: '',
  events: [],
  manual: [],
};
let client: QueryClient, root: Root, box: HTMLDivElement;
const copy = vi.fn();
let current = { ...report };
const button = (s: string) => Array.from(box.querySelectorAll('button')).find((b) => b.textContent?.includes(s))!;
async function mount() {
  const router = createMemoryRouter([{ path: '/workbench', element: <ReviewDesk /> }], {
    initialEntries: ['/workbench?report=monthly'],
  });
  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 15));
  });
}
beforeEach(() => {
  box = document.body.appendChild(document.createElement('div'));
  root = createRoot(box);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: copy } });
  vi.spyOn(apiClient, 'get').mockImplementation(async () => current);
  vi.spyOn(apiClient, 'post').mockImplementation(async () => {
    throw new Error('Unexpected change');
  });
});
afterEach(async () => {
  await act(async () => root.unmount());
  box.remove();
  client.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  copy.mockClear();
});
it('labels incomplete numbers and permits only the partial report, no send or write on copy', async () => {
  current = { ...report };
  await mount();
  expect(box.textContent).toContain('小红书粉丝总数');
  expect(box.textContent).toContain('13,977');
  expect(button('复制月报')).toBeUndefined();
  expect(box.querySelector('.mn-paste')).toBeNull();
  await act(async () => button('复制进展').click());
  expect(copy).toHaveBeenCalledWith(report.body);
  expect(box.querySelector('.mn-paste')?.getAttribute('href')).toBe(report.slackUrl);
  expect(apiClient.post).not.toHaveBeenCalled();
});
it('does not copy a superseded progress report after Slack figures change', async () => {
  current = { ...report };
  await mount();
  current = { ...report, version: 'B', body: 'Received new figures.' };
  await act(async () => button('复制进展').click());
  expect(copy).not.toHaveBeenCalled();
  expect(box.querySelector('.mn-paste')).toBeNull();
  expect(apiClient.post).not.toHaveBeenCalled();
});
it('copies a short reply separately and keeps delivered reports read-only', async () => {
  current = { ...report, status: 'sent', body: 'Actual delivery', quick: 'Brief', missing: [] };
  await mount();
  expect(box.textContent).toContain('Actual delivery');
  expect(box.querySelector('input[type=file]')).toBeNull();
  await act(async () => button('复制简报').click());
  expect(copy).toHaveBeenCalledWith('Brief');
  expect(apiClient.post).not.toHaveBeenCalled();
});


it('imports a calendar export directly, without sending the sheet to screenshot recognition', async () => {
  current = { ...report };
  vi.mocked(apiClient.post).mockResolvedValue({ ...report, version: 'B', body: 'Updated monthly draft' });
  await mount();
  const input = box.querySelector<HTMLInputElement>('input[type=file]')!;
  const file = new File(['月份,平台,粉丝总数\n2026-12,公众号,5000'], '公众号.csv', { type: 'text/csv' });
  Object.defineProperty(input, 'files', { configurable: true, value: [file] });
  await act(async () => {
    input.dispatchEvent(new Event('change', { bubbles: true }));
    await new Promise(resolve => setTimeout(resolve, 60));
  });
  expect(apiClient.post).toHaveBeenCalledWith('/review/monthly/import',
    expect.objectContaining({ name: '公众号.csv', period: '2026-12', version: 'A' }), { retry: false });
  expect(box.textContent).toContain('Updated monthly draft');
  expect(copy).not.toHaveBeenCalled();
});
