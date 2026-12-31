// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { documentApi } from '@/features/document/api';
import { substackApi } from '@/features/substack/api';
import { articlesApi } from '@/features/articles/api';
import * as skillsApiModule from '@/features/skills/api';
import { ArticleImportButtons } from './ArticleImportButtons';
import { articleStateLabel, findArticleLinks, isArticleUrl } from './articleLinks';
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
  function Destination() {
    return <span>{useLocation().search}</span>;
  }
  let root: Root;
  let host: HTMLDivElement;
  const project = { id: 'tpu-v8', title: 'TPU v8' };
  const links = [{ url: 'https://newsletter.semianalysis.com/p/tpu-v8', label: 'TPU v8' }];
  const source = { channel_id: 'C07BZ1KFT29', thread_ts: '1797129376.007669', channel_name: 'social' };

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
  });

  function notImported() {
    vi.spyOn(substackApi, 'lookupArticles').mockResolvedValue({
      items: [{ url: links[0].url, project_id: null, status: 'not_imported', progress: 0 }],
    });
  }

  async function render() {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/slack']}>
            <Routes>
              <Route path="/slack" element={<ArticleImportButtons links={links} source={source} />} />
              <Route path="/document/:id" element={<div>长文工作台</div>} />
              <Route path="/articles/:id" element={<div>文章工作台</div>} />
              <Route path="/workbench" element={<Destination />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>,
      );
    });
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  }

  async function click(text: string) {
    const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes(text));
    expect(button, text).toBeDefined();
    await act(async () => { button!.click(); });
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)); });
  }

  it('opens a verified excerpt beside its thread without importing a second time', async () => {
    const task = 'archive-' + 'a'.repeat(32);
    vi.spyOn(substackApi, 'lookupArticles').mockResolvedValue({
      items: [{ url: links[0].url, project_id: null, status: 'archived', progress: 0,
        edition: { task, kind: 'translated', title: '芯片（节选）', excerpt: true } }],
    });
    const start = vi.spyOn(substackApi, 'importArticle');
    await render();
    expect(host.textContent).not.toContain('翻译长文');
    await click('查看节选');
    const parameters = new URLSearchParams(host.textContent || '');
    expect(Object.fromEntries(parameters)).toEqual({ task, list: 'history', work: 'article', edition: 'translated' });
    expect(start).not.toHaveBeenCalled();
  });

  it('imports with the thread as source, starts the four-step translation and opens the workbench', async () => {
    notImported();
    const importArticle = vi.spyOn(substackApi, 'importArticle').mockResolvedValue({ project, already_imported: false } as never);
    const start = vi.spyOn(documentApi, 'startLongformWorkflow').mockResolvedValue({} as never);
    await render();
    await click('翻译长文：TPU v8');
    expect(importArticle).toHaveBeenCalledWith('https://newsletter.semianalysis.com/p/tpu-v8', undefined, source);
    expect(start).toHaveBeenCalledWith('tpu-v8', 'four-step', undefined, undefined, {
      model_scope: 'all',
      efficiency: { compact_review: false },
    });
    expect(host.textContent).toContain('长文工作台');
  });

  it('hands a new article to Codex and opens the article workbench', async () => {
    notImported();
    vi.spyOn(substackApi, 'importArticle').mockResolvedValue({ project, already_imported: false } as never);
    const html = new File(['<html></html>'], 'tpu-v8.html');
    vi.spyOn(articlesApi, 'sourceHtml').mockResolvedValue(html);
    const run = vi.spyOn(skillsApiModule, 'startRun').mockResolvedValue({ id: 'run1' } as never);
    const setRun = vi.spyOn(articlesApi, 'setClaudeRun').mockResolvedValue({ ok: true });
    const start = vi.spyOn(documentApi, 'startLongformWorkflow');
    await render();
    await click('Codex 精翻');
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ skill: 'four-step-translate', harness: 'codex', files: [html] }));
    expect(setRun).toHaveBeenCalledWith('tpu-v8', 'run1');
    expect(start).not.toHaveBeenCalled();
    expect(host.textContent).toContain('文章工作台');
  });

  it('shows how far an imported article got and just opens it', async () => {
    vi.spyOn(substackApi, 'lookupArticles').mockResolvedValue({
      items: [{ url: links[0].url, project_id: 'tpu-v8', status: 'translating', progress: 60 }],
    });
    const importArticle = vi.spyOn(substackApi, 'importArticle');
    await render();
    expect(host.textContent).toContain('翻译中 60% · TPU v8');
    expect(host.textContent).not.toContain('Codex 精翻');
    await click('翻译中 60%');
    expect(importArticle).not.toHaveBeenCalled();
    expect(host.textContent).toContain('长文工作台');
  });

  it('only opens an article that was imported in the meantime', async () => {
    notImported();
    vi.spyOn(substackApi, 'importArticle').mockResolvedValue({ project, already_imported: true } as never);
    const start = vi.spyOn(documentApi, 'startLongformWorkflow');
    await render();
    await click('翻译长文：TPU v8');
    expect(start).not.toHaveBeenCalled();
    expect(host.textContent).toContain('长文工作台');
  });
});

describe('articleStateLabel', () => {
  it.each([
    ['awaiting_terms', 0, '等你确认术语'],
    ['translating', 42, '翻译中 42%'],
    ['partial', 70, '翻了 70%'],
    ['translated', 100, '已翻完'],
    ['sent', 100, '已发送'],
    ['imported', 0, '已导入'],
  ] as const)('%s', (status, progress, label) => {
    expect(articleStateLabel({ url: 'u', project_id: 'p', status, progress })).toBe(label);
  });
});
