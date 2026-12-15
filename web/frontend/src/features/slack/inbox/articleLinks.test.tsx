// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { documentApi } from '@/features/document/api';
import { substackApi } from '@/features/substack/api';
import { ArticleImportButtons } from './ArticleImportButtons';
import { findArticleLinks, isArticleUrl } from './articleLinks';
import type { SlackMessage } from './types';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

const message = (overrides: Partial<SlackMessage>): SlackMessage => ({
  ts: '1.0', time: '', user_id: 'U1', user_name: 'A', is_me: false, mentions_me: false, subtype: null,
  segments: [], text: '', thread_ts: null, reply_count: 0, latest_reply: null, edited: false,
  files: [], attachments: [], reactions: [], permalink: '', ...overrides,
});

describe('isArticleUrl', () => {
  it.each([
    'https://newsletter.semianalysis.com/p/tpu-v8',
    'https://newsletter.semianalysis.com/p/tpu-v8/?utm_source=x',
    'https://semianalysis.com/2025/11/18/ai-racks-are-heavy/',
    'https://open.substack.com/pub/semianalysis/p/tpu-v8',
    'https://someone.substack.com/p/hello-world',
  ])('accepts %s', url => expect(isArticleUrl(url)).toBe(true));

  it.each([
    'https://x.com/SemiAnalysis_/status/1',
    'https://newsletter.semianalysis.com/',
    'https://semianalysis.com/about',
    'https://substack.com/@someone',
    'https://evil-semianalysis.com/p/x',
    'not a url',
  ])('rejects %s', url => expect(isArticleUrl(url)).toBe(false));
});

describe('findArticleLinks', () => {
  it('collects body links and preview cards once, preferring the card title', () => {
    const links = findArticleLinks([
      message({ segments: [
        { type: 'text', text: 'can you translate ' },
        { type: 'link', url: 'https://newsletter.semianalysis.com/p/tpu-v8?s=46', text: 'https://newsletter.semianalysis.com/p/tpu-v8?s=46' },
        { type: 'link', url: 'https://x.com/a/status/1', text: 'tweet' },
      ] }),
      message({ attachments: [{ service_name: 'SemiAnalysis', title: 'TPU v8 Deep Dive', title_link: 'https://newsletter.semianalysis.com/p/tpu-v8', text: '' }] }),
    ]);
    expect(links).toEqual([{ url: 'https://newsletter.semianalysis.com/p/tpu-v8?s=46', label: 'TPU v8 Deep Dive' }]);
  });

  it('falls back to the slug when only a bare link was posted', () => {
    const [link] = findArticleLinks([message({ segments: [
      { type: 'link', url: 'https://semianalysis.com/2025/11/18/ai-racks-are-heavy/', text: '' },
    ] })]);
    expect(link.label).toBe('ai racks are heavy');
  });
});

describe('ArticleImportButtons', () => {
  let root: Root;
  let host: HTMLDivElement;
  const project = { id: 'tpu-v8', title: 'TPU v8' };
  const links = [{ url: 'https://newsletter.semianalysis.com/p/tpu-v8', label: 'TPU v8' }];

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });

  async function renderAndClick() {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/slack']}>
            <Routes>
              <Route path="/slack" element={<ArticleImportButtons links={links} />} />
              <Route path="/document/:id" element={<div>工作台</div>} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>,
      );
    });
    await act(async () => { host.querySelector('button')!.click(); });
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)); });
  }

  it('imports, starts the four-step translation and opens the workbench', async () => {
    const importArticle = vi.spyOn(substackApi, 'importArticle').mockResolvedValue({ project, already_imported: false } as never);
    const start = vi.spyOn(documentApi, 'startLongformWorkflow').mockResolvedValue({} as never);
    await renderAndClick();
    expect(importArticle).toHaveBeenCalledWith('https://newsletter.semianalysis.com/p/tpu-v8');
    expect(start).toHaveBeenCalledWith('tpu-v8', 'four-step', undefined, undefined, {
      model_scope: 'all',
      efficiency: { compact_review: false },
    });
    expect(host.textContent).toContain('工作台');
  });

  it('only opens an article that was already imported', async () => {
    vi.spyOn(substackApi, 'importArticle').mockResolvedValue({ project, already_imported: true } as never);
    const start = vi.spyOn(documentApi, 'startLongformWorkflow');
    await renderAndClick();
    expect(start).not.toHaveBeenCalled();
    expect(host.textContent).toContain('工作台');
  });
});
