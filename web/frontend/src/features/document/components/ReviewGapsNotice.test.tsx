// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { documentApi } from '../api';
import { ReviewGapsNotice } from './ReviewGapsNotice';

let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function render(props: Partial<Parameters<typeof ReviewGapsNotice>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <ReviewGapsNotice projectId="p1" busy={false} onReview={vi.fn()} onSectionSelect={vi.fn()} {...props} />
    </QueryClientProvider>,
  ));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
}

it('lists the sections that fell back to the draft and re-reviews them', async () => {
  vi.spyOn(documentApi, 'getReviewGaps').mockResolvedValue({
    unreviewed_sections: [
      { section_id: '06', title: 'Labor supply', paragraphs: 12 },
      { section_id: '09', title: 'Foreign labor', paragraphs: 8 },
    ],
    manual_review_sections: [],
  });
  const onReview = vi.fn();
  const onSectionSelect = vi.fn();
  await render({ onReview, onSectionSelect });
  expect(host.textContent).toContain('有 2 章只有初译，没审校完（20 段）');
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('Foreign labor'))!.click());
  expect(onSectionSelect).toHaveBeenCalledWith('09');
  await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('重审这 2 章'))!.click());
  expect(onReview).toHaveBeenCalled();
});

it('stays hidden when every section was reviewed or while translating', async () => {
  const get = vi.spyOn(documentApi, 'getReviewGaps').mockResolvedValue({ unreviewed_sections: [], manual_review_sections: [] });
  await render();
  expect(host.textContent).toBe('');
  get.mockClear();
  await render({ busy: true });
  expect(get).not.toHaveBeenCalled();
  expect(host.textContent).toBe('');
});
