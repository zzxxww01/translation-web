import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Captions, CheckCircle2, FileText, Loader2, Mic, TriangleAlert } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import { AUTO_REPLY_MINUTES, startRun } from '@/features/skills/api';
import type { RunMeta } from '@/features/skills/types';
import { slackInboxApi, type MediaRunRecord } from './api';
import { ACTION_LABEL, actionsFor, mediaTask, runStateLabel, type MediaAction, type MediaLink } from './mediaLinks';

const ICON: Record<MediaAction, typeof Captions> = { subtitle: Captions, transcript: FileText, podcast: Mic };

async function getRun(runId: string): Promise<RunMeta | null> {
  try {
    return await apiClient.get<RunMeta>(`/skills/runs/${runId}`, { retry: false });
  } catch (error) {
    if (error instanceof ApiErrorWrapper && error.status === 404) return null; // 对话被删了
    throw error;
  }
}

/** Slack 里直接传的文件：先从翻译服务拿下来，再作为附件交给 Agent */
async function slackFile(link: MediaLink): Promise<File> {
  const response = await fetch(`/api/slack-inbox/files/${link.file_id}?download=true`);
  if (!response.ok) throw new Error(`没拿到 Slack 里的文件（${response.status}）`);
  const blob = await response.blob();
  return new File([blob], link.label || `${link.file_id}`, { type: blob.type });
}

/**
 * thread 里贴了 YouTube / 播客链接，或者直接传了音视频文件：
 * 视频「加中英字幕」（字幕 Agent）/「做中文播客」（播客 Agent）；播客和音频「双语文稿」/「做中文播客」。
 * 点了在 Claude 页开一个任务（等确认 10 分钟没人回会按推荐方案继续），记到这个 thread 上，跳到 Claude 页看。
 * 开过的任务在按钮位置显示「进行中 / 等你确认 / 已完成」，点了打开那段对话。
 */
export function MediaButtons({ links, channelId, threadTs, size = 'md' }: {
  links: MediaLink[];
  channelId: string;
  threadTs: string;
  size?: 'sm' | 'md';
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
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
      const task = mediaTask(link, action);
      const files = link.file_id ? [await slackFile(link)] : [];
      const run = await startRun({ ...task, files, autoReplyMinutes: AUTO_REPLY_MINUTES });
      try {
        await slackInboxApi.addMediaRun(channelId, threadTs, {
          run_id: run.id, action, target: link.url ?? link.file_id ?? '', label: link.label,
        });
        void queryClient.invalidateQueries({ queryKey: recordsKey });
      } catch {
        // 记不上只影响 Slack 里显示进度，任务已经开了
      }
      toast.success(`已交给${task.skill === 'podcast-cn-dubber' ? '播客' : '字幕'} Agent：${link.label}`);
      navigate(`/skills?run=${run.id}`);
    } catch (error) {
      toast.error(error instanceof ApiErrorWrapper && error.status === 401
        ? '先去 Claude 页登录一次（只需一次）'
        : `没能开始：${error instanceof Error ? error.message : '请重试'}`);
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
        const target = link.url ?? link.file_id;
        const mine = (records.data ?? []).filter(record => record.target === target);
        return (
          <span key={target} className="inline-flex max-w-full flex-wrap items-center gap-1">
            {actionsFor(link.kind).map(action => {
              const record = [...mine].reverse().find(item => item.action === action);
              const Icon = ICON[action];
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
                    title={`在 Claude 页打开这个任务：${link.label}`}>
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
                  title={`在 Claude 页开一个任务：${mediaTask(link, action).message}`}>
                  {working ? <Loader2 className={cn('shrink-0 animate-spin', icon)} /> : <Icon className={cn('shrink-0', icon)} />}
                  <span className="truncate">{working ? '交给 Agent…' : `${ACTION_LABEL[action]}：${link.label}`}</span>
                </button>
              );
            })}
          </span>
        );
      })}
    </>
  );
}
