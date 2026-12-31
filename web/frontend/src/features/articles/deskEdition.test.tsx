// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import { substackApi, type SubstackArticle } from '../substack/api';
import { ArticleSidebar } from './components/ArticleSidebar';
import { ArticleDesk } from './components/ArticleDesk';

vi.mock('@/features/document/components/NewProjectModal', () => ({ NewProjectModal: () => null }));

function Destination() {
  return <output>{useLocation().search}</output>;
}

it('separates dated originals from desk copies, opens the right task and leaves editable projects available', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} });
  const task = 'archive-' + '5'.repeat(32);
  const archived: SubstackArticle = {
    title: 'A research article', zh_title: '旧摘要的标题', slug: 'one', status: 'archived', post_date: '2022-04-12',
    edition: { task, kind: 'translated', title: '新的中文标题', excerpt: false },
    progress: 0, project_id: null, url: 'https://newsletter.semianalysis.com/p/one',
    subtitle: '', wordcount: 3400, cover_image: null, is_paid: false, zh_summary: '',
  };
  const old: SubstackArticle = { ...archived, edition: null, status: 'not_imported', title: 'Old post',
    zh_title: '早期原文', slug: 'old', url: 'https://newsletter.semianalysis.com/p/old' };
  const project: SubstackArticle = { ...archived, title: 'Existing project', zh_title: '已发原稿',
    edition: { task: 'archive-' + '6'.repeat(32), kind: 'restored', title: '另存版本', excerpt: false },
    status: 'sent', project_id: 'first', slug: 'first', url: 'https://newsletter.semianalysis.com/p/first' };
  const lookup = vi.spyOn(substackApi, 'listArticles').mockImplementation(async (_offset, _search, filter) => {
    const articles = filter === 'all' ? [archived, old, project] : filter === 'archived' ? [archived]
      : filter === 'imported' ? [project] : [old];
    return { articles, total: articles.length, pending_digests: 0, digesting: false, next_offset: null,
      counts: { all: 3, imported: 1, not_imported: 1, archived: 1, unsent: 0, sent: 1 } };
  });
  const props = { onSelectProject: vi.fn(), onSelectArticle: vi.fn() };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const host = document.createElement('div');
  const root = createRoot(host);
  const button = (name: string) => Array.from(host.querySelectorAll('button')).find(e => e.textContent?.includes(name))!;
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/articles']}><Routes>
        <Route path="/articles" element={<>
          <ArticleSidebar {...props} selectedProjectId={null} selectedSlug={null} />
          <ArticleDesk {...props} />
        </>} />
        <Route path="/workbench" element={<Destination />} />
      </Routes></MemoryRouter>
    </QueryClientProvider>));
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 60)); });
    expect(host.textContent).toContain('2022');
    expect(host.textContent).not.toContain('新到的文章');
    expect(button('新的中文标题').textContent).toContain('查看补译稿');
    await act(async () => button('已发原稿').click());
    expect(props.onSelectProject).toHaveBeenCalledWith('first');
    await act(async () => button('未建项目的译稿').click());
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)); });
    expect(lookup).toHaveBeenCalledWith(0, '', 'archived');
    await act(async () => button('新的中文标题').click());
    expect(host.querySelector('output')?.textContent).toContain('task=' + task);
    expect(props.onSelectArticle).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    client.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
