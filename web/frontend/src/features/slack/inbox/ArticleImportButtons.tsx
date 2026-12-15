import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { BookOpen, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { DEFAULT_TRANSLATION_METHOD } from '@/shared/constants';
import { documentApi } from '@/features/document/api';
import { errorText, isCookieError, substackApi } from '@/features/substack/api';
import type { ArticleLink } from './articleLinks';

/**
 * thread 里贴了 SemiAnalysis / Substack 文章链接时，一键导入成长文项目并开始翻译，然后进长文工作台。
 * 和 Substack 页「导入并翻译」同一套默认设置；之前导入过的只打开，不重开翻译。
 */
export function ArticleImportButtons({ links, size = 'md' }: { links: ArticleLink[]; size?: 'sm' | 'md' }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busyUrl, setBusyUrl] = useState<string | null>(null);

  const run = async (link: ArticleLink) => {
    setBusyUrl(link.url);
    try {
      const { project, already_imported } = await substackApi.importArticle(link.url);
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
      const open = () => navigate(`/document/${project.id}`);
      if (already_imported) {
        toast.info('这篇之前已经导入过了，直接打开');
        open();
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
      open();
    } catch (error) {
      if (isCookieError(error)) {
        toast.error(`${errorText(error, '需要订阅 cookie')}。去 Substack 页填好 cookie 再回来点一次`, {
          action: { label: '去 Substack 页', onClick: () => navigate('/substack') },
        });
      } else {
        toast.error(errorText(error, '导入失败'));
      }
    } finally {
      setBusyUrl(null);
    }
  };

  return (
    <>
      {links.map(link => (
        <button
          key={link.url}
          type="button"
          onClick={() => void run(link)}
          disabled={busyUrl !== null}
          className={cn(
            'inline-flex max-w-[18rem] items-center gap-1.5 rounded-lg border border-border-subtle bg-white text-text-secondary transition-colors hover:bg-bg-hover disabled:opacity-60',
            size === 'sm' ? 'px-2.5 py-1 text-xs' : 'px-3 py-1.5 text-sm'
          )}
          title={`导入这篇文章做长文翻译，并直接开始翻译：${link.url}`}
        >
          {busyUrl === link.url ? <Loader2 className={cn('shrink-0 animate-spin', size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4')} /> : <BookOpen className={cn('shrink-0', size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4')} />}
          <span className="truncate">{busyUrl === link.url ? '导入中…' : `翻译长文：${link.label}`}</span>
        </button>
      ))}
    </>
  );
}
