import { useEffect, type RefObject } from 'react';
import { ArrowLeft, ArrowUpRight, LocateFixed } from 'lucide-react';
import { DeskReturn } from '@/components/layout/DeskLinks';

/** Center exactly once. Polls and user scrolling must never force a jump back. */
export function SourceJump({ target, link, loading, latest }: {
  target: RefObject<HTMLDivElement | null>; link?: string; loading: boolean; latest?: () => void;
}) {
  const locate = () => target.current?.scrollIntoView?.({ block: 'center' });
  useEffect(() => {
    if (link) target.current?.scrollIntoView?.({ block: 'center' });
  }, [link, target]);
  return (
    <nav aria-label="工作台原消息" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border-subtle bg-primary-50/70 px-4 py-2 text-[13px] text-primary-700">
      <DeskReturn className="inline-flex min-h-7 items-center gap-1 font-semibold hover:underline">
        <ArrowLeft size={15} />返回工作台
      </DeskReturn>
      {link ? <>
        <button type="button" onClick={locate} className="inline-flex min-h-7 items-center gap-1 hover:underline">
          <LocateFixed size={15} />定位原消息
        </button>
        <a href={link} target="_blank" rel="noreferrer" className="inline-flex min-h-7 items-center gap-1 hover:underline">
          在 Slack 打开<ArrowUpRight size={14} />
        </a>
      </> : <span role="status">{loading ? '正在定位…' : '找不到原消息，可能已撤回'}</span>}
      {latest && <button type="button" onClick={latest} className="ml-auto min-h-7 hover:underline">查看最新对话</button>}
    </nav>
  );
}
