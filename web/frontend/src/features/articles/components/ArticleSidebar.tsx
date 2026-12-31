import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { editionAction, editionPath } from '@/features/substack/edition';
import { FilePlus2, Loader2, RefreshCw, Search } from 'lucide-react';
import { toast } from 'sonner';
import { useQueryClient } from '@tanstack/react-query';
import { cn } from '@/lib/utils';
import { substackApi, type ArticleFilter, type SubstackArticle } from '@/features/substack/api';
import { NewProjectModal } from '@/features/document/components/NewProjectModal';
import { useLibrary, useProjects } from '../hooks';
import { articleStatus, TONE } from '../lib/tracks';
import { StatusTag } from './StatusTag';

const FILTERS: { id: ArticleFilter; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'not_imported', label: '未导入' },
  { id: 'imported', label: '已导入' },
  { id: 'unsent', label: '未发送' },
  { id: 'sent', label: '已发送' },
];

// 列表项：选中时左边一条梅子色竖线 + 浅梅子底
const ITEM = 'relative w-full rounded-md px-3 py-2.5 text-left transition-colors';
const ITEM_SELECTED = 'bg-primary-50 before:absolute before:inset-y-2.5 before:left-0 before:w-[3px] before:rounded-full before:bg-primary-500';

const shortDate = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'numeric', day: 'numeric' });

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

interface ArticleSidebarProps {
  selectedSlug: string | null;
  selectedProjectId: string | null;
  onSelectArticle: (article: SubstackArticle) => void;
  onSelectProject: (projectId: string) => void;
}

/** 文章库的文章和自己的项目放在一个列表里，用筛选切换。 */
export function ArticleSidebar({ selectedSlug, selectedProjectId, onSelectArticle, onSelectProject }: ArticleSidebarProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<ArticleFilter>('all');
  const [input, setInput] = useState('');
  const search = useDebounced(input.trim(), 300);
  const library = useLibrary(filter, search);
  const projects = useProjects(filter === 'imported');
  const [syncing, setSyncing] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const sentinel = useRef<HTMLLIElement>(null);
  // 选中的那篇（比如从工作台返回）第一次出现在列表里时滚到看得见的地方；之后你自己滚就不再管
  const revealed = useRef<string | null>(null);
  const reveal = (key: string) => (element: HTMLButtonElement | null) => {
    if (!element || revealed.current === key) return;
    revealed.current = key;
    element.scrollIntoView?.({ block: 'nearest' });
  };

  const articles = useMemo(() => library.data?.pages.flatMap(page => page.articles) ?? [], [library.data]);
  const total = library.data?.pages[0]?.total ?? 0;
  const counts = library.data?.pages[0]?.counts;
  // 「已导入」里补上不在文章库里的项目（手动上传的）
  const otherProjects = useMemo(() => {
    if (filter !== 'imported' || !projects.data || library.hasNextPage) return [];
    const linked = new Set(articles.map(article => article.project_id).filter(Boolean));
    const keyword = search.toLowerCase();
    return projects.data.filter(project => !linked.has(project.id) && (!keyword || project.title.toLowerCase().includes(keyword)));
  }, [filter, projects.data, articles, library.hasNextPage, search]);

  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const observer = new IntersectionObserver(entries => {
      if (entries[0]?.isIntersecting && library.hasNextPage && !library.isFetchingNextPage) void library.fetchNextPage();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [library]);

  const sync = async () => {
    setSyncing(true);
    try {
      const result = await substackApi.syncArticles();
      toast.success(result.added ? `新增 ${result.added} 篇` : '没有新文章');
      await queryClient.invalidateQueries({ queryKey: ['articles', 'library'] });
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '同步失败');
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 border-b border-border-subtle px-3 pb-3 pt-4">
        <div className="flex items-center gap-2">
          <h2 className="flex-1 font-[family-name:var(--font-display)] text-base font-semibold text-text-primary">文章 <span className="ml-0.5 font-[family-name:var(--font-body)] text-xs font-normal tabular-nums text-text-muted">{total || ''}</span></h2>
          <button type="button" onClick={() => setImportOpen(true)} title="导入文章：粘贴链接或上传 HTML / Markdown" aria-label="导入文章"
            className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-text-secondary hover:bg-ink-wash hover:text-text-primary">
            <FilePlus2 className="h-3.5 w-3.5" /> 导入
          </button>
          <button type="button" onClick={sync} disabled={syncing} title="去 Substack 看有没有新文章" aria-label="同步文章库" className="inline-flex h-7 w-7 items-center justify-center rounded-md text-text-muted hover:bg-ink-wash hover:text-text-primary disabled:opacity-50">
            <RefreshCw className={cn('h-3.5 w-3.5', syncing && 'animate-spin')} />
          </button>
        </div>
        <label className="flex h-9 items-center gap-2 rounded-lg border border-border bg-white px-3 focus-within:border-primary-400 focus-within:ring-[3px] focus-within:ring-primary-500/12">
          <Search className="h-3.5 w-3.5 text-text-muted" />
          <input value={input} onChange={event => setInput(event.target.value)} placeholder="搜索标题" aria-label="搜索文章" className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-text-disabled" />
        </label>
        <div className="flex flex-wrap gap-y-1 rounded-xl bg-bg-inset p-[3px]" role="group" aria-label="筛选文章">
          {FILTERS.map(item => (
            <button
              key={item.id}
              type="button"
              aria-pressed={filter === item.id}
              onClick={() => setFilter(item.id)}
              title={item.id === 'unsent' ? '翻译完了还没标记已发送' : undefined}
              className={cn('flex-auto whitespace-nowrap rounded-full px-1 py-1 text-xs transition-colors', filter === item.id ? 'bg-white font-medium text-text-primary shadow-thumb' : 'text-text-muted hover:text-text-primary')}
            >
              {item.id === 'not_imported' && counts?.archived ? '仅原文' : item.label}
              {/* 「全部」的数和标题旁的总数一样，不写：340px 宽的侧栏放不下五个带数的按钮 */}
              {item.id !== 'all' && counts?.[item.id] !== undefined && <span className="ml-0.5 tabular-nums opacity-70">{counts[item.id]}</span>}
            </button>
          ))}
        </div>
        {(filter === 'archived' || (filter === 'all' && !!counts?.archived)) && (
          <button type="button" aria-pressed={filter === 'archived'}
            onClick={() => setFilter(filter === 'archived' ? 'all' : 'archived')}
            className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-xs text-primary-700 hover:bg-primary-50 aria-pressed:bg-primary-50">
            <span>未建项目的译稿 <b className="ml-1 tabular-nums">{counts?.archived ?? 0}</b></span>
            <span>{filter === 'archived' ? '返回全部' : '只看这些 →'}</span>
          </button>
        )}
      </div>

      <ul className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
        {library.isPending && <li className="px-3 py-6 text-center text-sm text-text-muted">读取文章库…（第一次要把清单拉下来，十几秒）</li>}
        {library.error && <li className="px-3 py-6 text-center text-sm text-error">文章库读不到：{library.error.message}</li>}
        {!library.isPending && !articles.length && !otherProjects.length && (
          <li className="px-3 py-6 text-center text-sm text-text-muted">没有符合的文章</li>
        )}
        {articles.map(article => {
          const selected = article.project_id ? article.project_id === selectedProjectId : article.slug === selectedSlug;
          const status = articleStatus(article.status, article.progress);
          const copy = article.edition;
          const archiveOnly = copy && !article.project_id;
          return (
            <li key={article.url}>
              <button
                type="button"
                ref={selected ? reveal(article.url) : undefined}
                onClick={() => {
                  if (article.project_id) onSelectProject(article.project_id);
                  else if (copy) navigate(editionPath(copy));
                  else onSelectArticle(article);
                }}
                className={cn(ITEM, selected ? ITEM_SELECTED : 'hover:bg-bg-hover')}
              >
                <span className="line-clamp-2 font-[family-name:var(--font-display)] text-[15px] font-semibold leading-snug text-text-primary">{archiveOnly ? copy.title : article.zh_title || article.title}</span>
                {(article.zh_title || archiveOnly) && <span className="mt-0.5 block truncate font-[family-name:var(--font-source)] text-[13px] italic text-text-muted">{article.title}</span>}
                <span className="mt-1.5 flex items-center gap-2 text-[11px] text-text-muted">
                  <span className="tabular-nums">{Number.isFinite(Date.parse(article.post_date)) ? shortDate.format(Date.parse(article.post_date)) : ''}</span>
                  {article.is_paid && <span className="rounded border border-border px-1 leading-4">付费</span>}
                  {archiveOnly && <StatusTag status={{ text: editionAction(copy), tone: copy.excerpt ? 'wait' : 'done' }} />}
                  {status && <StatusTag status={status} />}
                </span>
                {/* 进度条只在翻到一半时显示；翻完的只留右边那行「已翻译」，不再每篇底下一条绿线 */}
                {status && status.percent > 0 && status.percent < 100 && (
                  <span className="mt-1.5 block h-0.5 overflow-hidden rounded-full bg-bg-tertiary" aria-hidden>
                    <span className={cn('block h-full rounded-full', TONE[status.tone].bar)} style={{ width: `${status.percent}%` }} />
                  </span>
                )}
              </button>
              {copy && <button type="button" className="mb-1 rounded-md px-3 py-1.5 text-xs text-primary-700 hover:bg-primary-50"
                onClick={() => archiveOnly ? onSelectArticle(article) : navigate(editionPath(copy))}>
                {archiveOnly ? '看摘要与导入选项' : editionAction(copy) + ' →'}
              </button>}
            </li>
          );
        })}
        <li ref={sentinel} aria-hidden className="h-px" />
        {library.isFetchingNextPage && (
          <li className="flex justify-center py-3 text-text-muted"><Loader2 className="h-4 w-4 animate-spin" /></li>
        )}
        {otherProjects.length > 0 && (
          <>
            <li className="px-3 pb-1 pt-4 text-xs text-text-muted">不在文章库里的项目</li>
            {otherProjects.map(project => (
              <li key={project.id}>
                <button
                  type="button"
                  ref={project.id === selectedProjectId ? reveal(project.id) : undefined}
                  onClick={() => onSelectProject(project.id)}
                  className={cn(ITEM, project.id === selectedProjectId ? ITEM_SELECTED : 'hover:bg-bg-hover')}
                >
                  <span className="line-clamp-2 font-[family-name:var(--font-display)] text-[15px] font-semibold leading-snug text-text-primary">{project.title}</span>
                  <span className="mt-0.5 block text-[11px] text-text-muted">
                    {project.sent_at ? '已发送' : `已译 ${Math.round(project.progress?.percent ?? 0)}%`}
                  </span>
                </button>
              </li>
            ))}
          </>
        )}
      </ul>
      <NewProjectModal isOpen={importOpen} onClose={() => setImportOpen(false)} onProjectCreated={id => {
        setImportOpen(false);
        void queryClient.invalidateQueries({ queryKey: ['articles'] });
        onSelectProject(id);
      }} />
    </div>
  );
}
