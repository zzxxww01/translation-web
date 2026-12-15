import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { MessageSquareText } from 'lucide-react';
import { cn } from '@/lib/utils';
import { substackApi } from '@/features/substack/api';

/** 这篇是从 Slack thread 里点「翻译长文」导入的：显示来源，一点回到原 thread（回复同事、标已读）。 */
export function SlackSourceLink({ projectId, className }: { projectId: string; className?: string }) {
  const navigate = useNavigate();
  const source = useQuery({
    queryKey: ['slack-source', projectId],
    queryFn: () => substackApi.slackSource(projectId),
    staleTime: Infinity,
    retry: false,
    select: data => data.slack,
  });
  const slack = source.data;
  if (!slack) return null;
  return (
    <button
      type="button"
      onClick={() => navigate(`/slack?tc=${slack.channel_id}&t=${slack.thread_ts}`)}
      className={cn('flex w-full items-center gap-1.5 rounded-md border border-border-subtle bg-white px-2.5 py-1.5 text-left text-xs text-text-secondary hover:bg-bg-hover', className)}
      title="回到要你翻这篇的 Slack thread"
    >
      <MessageSquareText className="h-3.5 w-3.5 shrink-0 text-primary-500" />
      <span className="min-w-0 flex-1 truncate">来自 Slack{slack.channel_name ? ` · #${slack.channel_name}` : ''}</span>
      <span className="shrink-0 text-primary-700">回到 thread</span>
    </button>
  );
}
