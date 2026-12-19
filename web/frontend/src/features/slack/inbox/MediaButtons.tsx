import { list, notice, states, toolName } from '@/features/leaf/api';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Captions, CheckCircle2, Clapperboard, FileText, Loader2, Mic, TriangleAlert } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import type { RunMeta } from '@/features/skills/types';
import { slackInboxApi, type MediaRunRecord } from './api';
import { mediaRunError, startMediaRun } from './mediaRuns';
import { ACTION_LABEL, actionsFor, mediaTask, runStateLabel, type MediaAction, type MediaLink } from './mediaLinks';

const ICON: Record<MediaAction, typeof Captions> = { short: Clapperboard, subtitle: Captions, transcript: FileText, podcast: Mic };

async function getRun(runId: string): Promise<RunMeta | null> {
  try {
    return await apiClient.get<RunMeta>(`/skills/runs/${runId}`, { retry: false });
  } catch (error) {
    if (error instanceof ApiErrorWrapper && error.status === 404) return null; // 对话被删了
    throw error;
  }
}

export function MediaButtons({ links, channelId, threadTs, size = 'md' }: {
  links: MediaLink[];
  channelId: string;
  threadTs: string;
  size?: 'sm' | 'md';
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const board = useQuery({ queryKey:['leaf'], queryFn:list, refetchInterval: 10000, staleTime:5000 });
  const projects = Object.values(board.data?.projects ?? {}).filter(p => p.threads.some(([c,t]) => c===channelId && t===threadTs));
  const recordsKey = ['slack-inbox', 'media-runs', channelId, threadTs];
  const records = useQuery({
    queryKey: recordsKey,
    queryFn: () => slackInboxApi.mediaRuns(channelId, threadTs),
    select: data => data.runs,
    staleTime: 15_000,
  });
  const runs = useQueries({
    queries: (records.data ?? []).map(record => ({
      queryKey: ['skills', 'run', record.run_id],
      queryFn: () => getRun(record.run_id),
      staleTime: 10_000,
      refetchInterval: (query: { state: { data?: RunMeta | null } }) =>
        (runStateLabel(query.state.data).tone === 'busy' ? 20_000 : false),
    })),
  });
  const runOf = (record: MediaRunRecord) => runs[(records.data ?? []).indexOf(record)];

  const start = async (link: MediaLink, action: MediaAction) => {
    const key = `${link.url ?? link.file_id}:${action}`;
    setBusy(key);
    try {
      const project = await startMediaRun(link, action, channelId, threadTs);
      void queryClient.invalidateQueries({ queryKey: recordsKey });
      toast.success(`已交给${action === 'podcast' ? '播客' : '字幕'} Agent：${link.label}`);
      navigate(`/media?p=${project}`);
    } catch (error) {
      toast.error(mediaRunError(error));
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
      <small className="basis-full text-text-muted">{notice}</small>
      {links.length>3 && <button type="button" className="text-xs text-primary-700" onClick={()=>setExpanded(!expanded)}>{expanded?'收起':'展开全部'} · {links.length} 项</button>}
      {(expanded?links:links.slice(0,3)).map(link => {
        const target = link.url ?? link.file_id;
        const mine = (records.data ?? []).filter(record => record.target === target);
        return (
          <span key={target} className="inline-flex max-w-full flex-wrap items-center gap-1">
            {actionsFor(link).map(action => {
              const record = [...mine].reverse().find(item => item.action === action);
              const Icon = ICON[action];
              for (const project of projects) {
                const job = [...project.jobs].reverse().find(j => j.action===action && board.data?.assets[j.asset]?.target===target);
                if(job) return <button key={action} type="button" className={cn(base,'bg-primary-50 text-primary-700')} onClick={()=>navigate('/media?p='+project.id)}>
                  {ACTION_LABEL[action]} · {job.stale?'需更新':states[job.state]} · {link.label}
                </button>;
              }
              if (record) {
                const query = runOf(record);
                const state = query?.isLoading ? null : runStateLabel(query?.data);
                return (
                  <button key={action} type="button" onClick={() => navigate(`/skills?run=${record.run_id}`)}
                    className={cn(base,
                      state?.tone === 'done' ? 'border-success/30 bg-success/10 text-success hover:bg-success/15'
                        : state?.tone === 'error' ? 'border-error/30 bg-error/5 text-error hover:bg-error/10'
                          : state?.tone === 'wait' ? 'border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100'
                            : 'border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-100')}
                    title={`在 Agent 页打开这个任务：${link.label}`}>
                    {!state || state.tone === 'busy' ? <Loader2 className={cn('shrink-0 animate-spin', icon)} />
                      : state.tone === 'done' ? <CheckCircle2 className={cn('shrink-0', icon)} />
                        : state.tone === 'error' ? <TriangleAlert className={cn('shrink-0', icon)} />
                          : <Icon className={cn('shrink-0', icon)} />}
                    <span className="truncate">{`${ACTION_LABEL[action]} · ${state?.text ?? '…'} · ${link.label}`}</span>
                  </button>
                );
              }
              const working = busy === `${target}:${action}`;
              return (
                <button key={action} type="button" onClick={() => void start(link, action)} disabled={busy !== null}
                  className={cn(base, 'border-border-subtle bg-white text-text-secondary hover:bg-bg-hover')}
                  title={`使用 ${toolName(action)}：${mediaTask(link, action).message}`}>
                  {working ? <Loader2 className={cn('shrink-0 animate-spin', icon)} /> : <Icon className={cn('shrink-0', icon)} />}
                  <span className="truncate">{working ? '交给 Agent…' : `${ACTION_LABEL[action]}：${link.label} · ${toolName(action)}`}</span>
                </button>
              );
            })}
            <button type="button" className="text-xs text-primary-700" onClick={()=>navigate('/workbench?'+new URLSearchParams({channel:channelId,thread:threadTs,target:target??''}))}>加入工作台 / 关联已有项目</button>
          </span>
        );
      })}
    </>
  );
}
