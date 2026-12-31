import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, CheckCircle2, Loader2, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { DEFAULT_TRANSLATION_METHOD } from '@/shared/constants';
import { documentApi } from '@/features/document/api';
import { loadAgentChoice } from '@/features/articles/lib/agentChoice';
import { harnessLabel } from '@/features/skills/harness';
import { startClaudeTrack } from '@/features/articles/lib/claude';
import {
  errorText, isCookieError, substackApi, type ArticleStatus, type SlackSource,
} from '@/features/substack/api';
import { articleStateLabel, type ArticleLink } from './articleLinks';
import { editionAction, editionPath } from '@/features/substack/edition';

const IN_PROGRESS: ArticleStatus[] = ['awaiting_terms', 'translating'];

type Mode = 'web' | 'claude';

/**
 * thread 里贴了 SemiAnalysis / Substack 文章链接时：
 * - 没导入过：「翻译长文」= 导入并按四步法开翻，进长文工作台；「Claude 精翻」= 导入后交给 Claude（four-step-translate），
 *   进文章工作台看进度，翻完在那里导回译本。两种都记下是从哪个 thread 来的，工作台能跳回来。
 * - 导入过：显示翻到哪了（翻译中 60% / 已翻完…），点了直接打开，不重复导入、不重开翻译。
 */
export function ArticleImportButtons({ links, source, size = 'md' }: {
  links: ArticleLink[];
  /** 这些链接所在的 Slack thread；导入时记下来 */
  source?: SlackSource;
  size?: 'sm' | 'md';
}) {
  const choice = loadAgentChoice();
  const tool = harnessLabel(choice.harness);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<{ url: string; mode: Mode } | null>(null);
  const urls = links.map(link => link.url);
  const lookup = useQuery({
    queryKey: ['article-lookup', urls],
    queryFn: () => substackApi.lookupArticles(urls),
    enabled: urls.length > 0,
    staleTime: 15_000,
    // 在翻的时候过一会儿再看一眼进度
    refetchInterval: query => (query.state.data?.items.some(item => IN_PROGRESS.includes(item.status)) ? 20_000 : false),
  });
  const stateOf = (url: string) => {
    const item = lookup.data?.items.find(entry => entry.url === url);
    return item?.project_id || item?.edition ? item : null;
  };

  const run = async (link: ArticleLink, mode: Mode) => {
    setBusy({ url: link.url, mode });
    try {
      const { project, already_imported } = await substackApi.importArticle(link.url, undefined, source);
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
      void queryClient.invalidateQueries({ queryKey: ['article-lookup'] });
      if (already_imported) {
        toast.info(mode === 'claude' ? '这篇之前已经导入过了：在文章工作台里可以交给 Agent' : '这篇之前已经导入过了，直接打开');
        navigate(mode === 'claude' ? `/articles/${project.id}` : `/document/${project.id}`);
        return;
      }
      if (mode === 'claude') {

        try {
          await startClaudeTrack(project.id, choice, project.title);

          toast.success(`已交给 ${tool} 精翻：${project.title}`);
        } catch (error) {
          toast.error(`已导入，但没能交给 ${tool}：${errorText(error, '在文章工作台里再点一次「交给 Agent」')}`);
        }
        navigate(`/articles/${project.id}`);
        return;
      }
      try {
        await documentApi.startLongformWorkflow(project.id, DEFAULT_TRANSLATION_METHOD, undefined, undefined, {
          model_scope: 'all',
          efficiency: { compact_review: false },
        });
        toast.success(`已开始翻译：${project.title}`);
      } catch (error) {
        toast.error(`已导入，但启动翻译失败：${errorText(error, '请在项目页手动开始')}`);
      }
      navigate(`/document/${project.id}`);
    } catch (error) {
      if (isCookieError(error)) {
        toast.error(`${errorText(error, '需要订阅 cookie')}。去 Substack 页填好 cookie 再回来点一次`, {
          action: { label: '去 Substack 页', onClick: () => navigate('/substack') },
        });
      } else {
        toast.error(errorText(error, '导入失败'));
      }
    } finally {
      setBusy(null);
    }
  };

  const small = size === 'sm';
  const icon = small ? 'h-3.5 w-3.5' : 'h-4 w-4';
  const base = cn(
    'inline-flex max-w-[18rem] items-center gap-1.5 rounded-lg border transition-colors disabled:opacity-60',
    small ? 'px-2.5 py-1 text-xs' : 'px-3 py-1.5 text-sm',
  );

  return (
    <>
      {links.map(link => {
        const state = stateOf(link.url);
        if (state?.edition && (!state.project_id || state.status === 'sent')) {
          const edition = state.edition;
          return (
            <button key={link.url} type="button" className={cn(base, 'border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-100')}
              title={edition.title} onClick={() => navigate(editionPath(edition))}>
              <BookOpen className={cn('shrink-0', icon)} />
              <span className="truncate">{state.status === 'sent' && '已发送 · '}{editionAction(edition)} · {link.label}</span>
            </button>
          );
        }
        if (state) {
          const done = state.status === 'translated' || state.status === 'sent';
          return (
            <button
              key={link.url}
              type="button"
              onClick={() => navigate(`/document/${state.project_id}`)}
              className={cn(base, done
                ? 'border-success/30 bg-success/10 text-success hover:bg-success/15'
                : 'border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-100')}
              title={`已导入长文翻译，点开工作台：${link.url}`}
            >
              {done ? <CheckCircle2 className={cn('shrink-0', icon)} />
                : IN_PROGRESS.includes(state.status) ? <Loader2 className={cn('shrink-0 animate-spin', icon)} />
                  : <BookOpen className={cn('shrink-0', icon)} />}
              <span className="truncate">{`${articleStateLabel(state)} · ${link.label}`}</span>
            </button>
          );
        }
        if (lookup.isPending) return <span key={link.url} className={cn(base, 'text-text-muted')}>
          <Loader2 className={cn('animate-spin', icon)} /> 正在查找译稿
        </span>;
        if (lookup.isError) return <button type="button" key={link.url} className={cn(base, 'border-border-subtle')}
          disabled={lookup.isFetching} onClick={() => void lookup.refetch()}>重新查找译稿 · {link.label}</button>;
        const working = busy?.url === link.url;
        return (
          <span key={link.url} className="inline-flex max-w-full items-center gap-1">
            <button
              type="button"
              onClick={() => void run(link, 'web')}
              disabled={busy !== null}
              className={cn(base, 'border-border-subtle bg-white text-text-secondary hover:bg-bg-hover')}
              title={`导入这篇文章做长文翻译，并直接开始翻译（网页四步法）：${link.url}`}
            >
              {working && busy?.mode === 'web' ? <Loader2 className={cn('shrink-0 animate-spin', icon)} /> : <BookOpen className={cn('shrink-0', icon)} />}
              <span className="truncate">{working && busy?.mode === 'web' ? '导入中…' : `翻译长文：${link.label}`}</span>
            </button>
            <button
              type="button"
              onClick={() => void run(link, 'claude')}
              disabled={busy !== null}
              className={cn(base, 'shrink-0 border-border-subtle bg-white text-text-secondary hover:bg-bg-hover')}
              title={`导入后交给 ${tool} 精翻，在文章工作台看进度、导回译本`}
            >
              {working && busy?.mode === 'claude' ? <Loader2 className={cn('shrink-0 animate-spin', icon)} /> : <Sparkles className={cn('shrink-0', icon)} />}
              <span>{working && busy?.mode === 'claude' ? `交给 ${tool}…` : `${tool} 精翻`}</span>
            </button>
          </span>
        );
      })}
    </>
  );
}
