import { useState, type ReactNode } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCheck, ChevronDown, ChevronRight, Clapperboard, Loader2, RefreshCw, Send, Sparkles, Undo2 } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { draftsApi } from '@/features/post/drafts';
import { slackInboxApi } from './api';
import { useSaveSlackSettings, useSlackSettings } from './hooks';
import { clockTime, dayLabel } from './lib';
import { MediaButtons } from './MediaButtons';
import { mediaRunError, startMediaRun } from './mediaRuns';
import { batchShortVideos, REPOST_STATE, SUGGESTION, type ShortVideo } from './repost';
import type { RepostItem } from './types';

function when(ts: string) {
  return dayLabel(ts) === '今天' ? clockTime(ts) : dayLabel(ts).replace(/ .*/, '');
}

const QUEUE_KEY = ['slack-inbox', 'repost-queue'] as const;

function RepostCard({ item, onOpen, onTranslate, selected, onToggle, ran }: {
  item: RepostItem;
  onOpen: (channelId: string, threadTs: string) => void;
  onTranslate: (channelId: string, threadTs: string) => void;
  selected: Set<string>;
  onToggle: (fileId: string) => void;
  ran: Set<string>;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const state = REPOST_STATE[item.state];
  const suggestion = item.suggestion ? SUGGESTION[item.suggestion.verdict] : null;
  const refresh = () => queryClient.invalidateQueries({ queryKey: QUEUE_KEY });

  const act = async (what: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await what();
      toast.success(done);
      await refresh();
    } catch (error) {
      toast.error(`没改成：${error instanceof Error ? error.message : '请重试'}`);
    } finally {
      setBusy(false);
    }
  };
  const draftId = item.draft?.id;
  const videos = item.media_links.filter(link => link.kind === 'video' && link.file_id);

  return (
    <div className={cn(
      'flex gap-3 rounded-xl border border-border-subtle bg-white px-4 py-3 shadow-sm',
      item.done && 'bg-white/60 shadow-none',
    )}>
      {item.first_image ? (
        <img src={`/api/slack-inbox/files/${item.first_image}`} alt="" loading="lazy"
          className="h-16 w-16 shrink-0 rounded-lg border border-border-subtle object-cover" />
      ) : (
        <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-lg bg-bg-hover text-text-muted">
          {videos.length ? <Clapperboard className="h-5 w-5" /> : <Sparkles className="h-5 w-5" />}
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-2">
          <p className="min-w-0 flex-1 text-[14px] font-medium leading-snug text-text-primary">{item.title || '（没有正文）'}</p>
          <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium', state.tone)}>{state.label}</span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-1.5 text-xs text-text-muted">
          <span>{item.author}</span>
          <span>· {when(item.thread_ts)}</span>
          {item.reply_count > 0 && <span>· {item.reply_count} 条回复</span>}
          {item.image_count > 0 && <span>· {item.image_count} 张图</span>}
          {item.draft?.send_time?.shanghai_label && <span>· 建议 {item.draft.send_time.shanghai_label} 发</span>}
        </div>
        {suggestion && item.suggestion && (
          <p className="mt-1.5 text-xs">
            <span className={cn('mr-1.5 rounded px-1.5 py-0.5 font-medium', suggestion.tone)}>{suggestion.label}</span>
            <span className="text-text-secondary">{item.suggestion.reason}</span>
          </p>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {item.draft && !item.draft.no_post ? (
            <button type="button" onClick={() => onTranslate(item.channel_id, item.thread_ts)}
              className="inline-flex items-center gap-1 rounded-lg bg-primary-500 px-2.5 py-1 text-xs font-medium text-white hover:bg-primary-600">
              <Sparkles className="h-3.5 w-3.5" /> 看译文
            </button>
          ) : (
            <button type="button" onClick={() => onTranslate(item.channel_id, item.thread_ts)}
              className="rounded-lg border border-primary-200 px-2.5 py-1 text-xs text-primary-700 hover:bg-primary-50">
              {item.state === 'no_post' ? '重新提取' : '现在翻译'}
            </button>
          )}
          <button type="button" onClick={() => onOpen(item.channel_id, item.thread_ts)}
            className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:bg-bg-hover">
            打开帖子
          </button>
          {draftId && !item.draft?.no_post && (
            <button type="button" disabled={busy}
              onClick={() => void act(() => draftsApi.setSent(draftId, item.state !== 'sent'), item.state === 'sent' ? '已撤销「已发」' : '标成已发')}
              className="inline-flex items-center gap-1 rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:bg-bg-hover disabled:opacity-60">
              {item.state === 'sent' ? <Undo2 className="h-3.5 w-3.5" /> : <Send className="h-3.5 w-3.5" />}
              {item.state === 'sent' ? '撤销已发' : '已发'}
            </button>
          )}
          {item.state !== 'sent' && (
            <button type="button" disabled={busy}
              onClick={() => void act(() => slackInboxApi.setRepostSkipped(item.channel_id, item.thread_ts, item.state !== 'skipped'),
                item.state === 'skipped' ? '放回待处理' : '已跳过')}
              className="rounded-lg border border-border-subtle px-2.5 py-1 text-xs text-text-secondary hover:bg-bg-hover disabled:opacity-60">
              {item.state === 'skipped' ? '不跳过了' : '跳过'}
            </button>
          )}
          {!!item.media_links.length && (
            <MediaButtons links={item.media_links} channelId={item.channel_id} threadTs={item.thread_ts} size="sm" />
          )}
        </div>
        {videos.filter(v => !ran.has(v.file_id as string)).map(video => (
          <label key={video.file_id} className="mt-2 flex cursor-pointer items-center gap-2 text-xs text-text-secondary">
            <input type="checkbox" checked={selected.has(video.file_id as string)} onChange={() => onToggle(video.file_id as string)}
              className="h-3.5 w-3.5 accent-primary-500" />
            批量做短视频：{video.label}
          </label>
        ))}
      </div>
    </div>
  );
}

/**
 * 「待搬运」（2026-12-15）：搬运频道里最近几天的每个新帖，后台已经提取、翻好、起好标题，
 * 带「发 / 发英文原文就行 / 不建议搬」的建议。逐条看译文 → 发了点「已发」，不搬点「跳过」。
 * Slack 里传的短视频可以勾选几条，一次交给字幕 Agent 做中文字幕 + 小红书 / 视频号文案（工作台一条条排队）。
 */
export function RepostView({ tabs, onOpen, onTranslate }: {
  tabs?: ReactNode;
  onOpen: (channelId: string, threadTs: string | null) => void;
  onTranslate: (channelId: string, threadTs: string) => void;
}) {
  const queryClient = useQueryClient();
  const [days, setDays] = useState(3);
  const [showDone, setShowDone] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [batching, setBatching] = useState(false);
  const settings = useSlackSettings();
  const saveSettings = useSaveSlackSettings();
  const queue = useQuery({
    queryKey: [...QUEUE_KEY, days],
    queryFn: () => slackInboxApi.repostQueue(days),
    refetchInterval: 60_000,
  });
  const items = queue.data?.items ?? [];
  const pending = items.filter(i => !i.done);
  const done = items.filter(i => i.done);
  const auto = settings.data?.auto_translate_repost ?? true;

  // 已经开过任务的视频不再给勾选（和 MediaButtons 共用缓存）
  const withVideos = items.filter(i => i.media_links.some(l => l.kind === 'video' && l.file_id));
  const records = useQueries({
    queries: withVideos.map(i => ({
      queryKey: ['slack-inbox', 'media-runs', i.channel_id, i.thread_ts],
      queryFn: () => slackInboxApi.mediaRuns(i.channel_id, i.thread_ts),
      staleTime: 15_000,
    })),
  });
  const ran = new Set(records.flatMap(r => (r.data?.runs ?? []).filter(run => run.action === 'short').map(run => run.target)));
  const videos: ShortVideo[] = batchShortVideos(items, selected, ran);

  const toggle = (fileId: string) => setSelected(prev => {
    const next = new Set(prev);
    if (next.has(fileId)) next.delete(fileId);
    else next.add(fileId);
    return next;
  });

  const runBatch = async () => {
    setBatching(true);
    let ok = 0;
    for (const video of videos) {
      try {
        await startMediaRun(video.link, 'short', video.channelId, video.threadTs);
        ok += 1;
      } catch (error) {
        toast.error(`${video.link.label}：${mediaRunError(error)}`);
      }
    }
    setBatching(false);
    setSelected(new Set());
    void queryClient.invalidateQueries({ queryKey: ['slack-inbox', 'media-runs'] });
    if (ok) toast.success(`已交给字幕 Agent ${ok} 条短视频，工作台会一条条排队做（中文字幕 + 小红书 / 视频号文案）`);
  };

  const channelNames = [...new Set(items.map(i => i.channel_name))];

  return (
    <div className="h-full overflow-auto">
      <div className="mx-auto max-w-2xl px-6 pb-12 pt-6">
        {tabs}
        <div className="flex items-end gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-xl font-semibold text-text-primary" style={{ fontFamily: 'var(--font-display)' }}>待搬运</h2>
            <p className="mt-0.5 text-xs text-text-muted">
              {channelNames.length ? channelNames.map(n => `#${n}`).join('、') : '搬运频道'} 最近 {days} 天的新帖，后台已翻好；发了点「已发」，不搬点「跳过」
            </p>
          </div>
          <select value={days} onChange={e => setDays(Number(e.target.value))} aria-label="看最近几天"
            className="rounded-md border border-border-subtle bg-white px-2 py-1 text-xs text-text-secondary">
            <option value={1}>1 天</option>
            <option value={3}>3 天</option>
            <option value={7}>7 天</option>
          </select>
          <button type="button" onClick={() => void queue.refetch()} disabled={queue.isFetching}
            className="rounded-md p-1.5 text-text-muted hover:bg-bg-hover hover:text-text-primary" title="刷新" aria-label="刷新">
            <RefreshCw className={cn('h-4 w-4', queue.isFetching && 'animate-spin')} />
          </button>
        </div>

        <label className="mt-4 flex cursor-pointer items-center gap-3 rounded-xl border border-border-subtle bg-white/70 px-4 py-2.5">
          <Sparkles className="h-4 w-4 shrink-0 text-primary-500" />
          <span className="min-w-0 flex-1 text-sm text-text-primary">
            频道里每个新帖都自动翻好
            <span className="block text-xs text-text-muted">发出 15 分钟后（等作者贴完）自动找原文、翻译、起标题、给建议，每分钟最多 3 个</span>
          </span>
          <button type="button" role="switch" aria-checked={auto}
            onClick={() => saveSettings.mutate({ auto_translate_repost: !auto })}
            className={cn('relative h-6 w-11 shrink-0 rounded-full transition-colors', auto ? 'bg-primary-500' : 'bg-border')}>
            <span className={cn('absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all', auto ? 'left-[22px]' : 'left-0.5')} />
          </button>
        </label>

        {videos.length > 0 && (
          <div className="sticky top-0 z-10 mt-4 flex items-center gap-3 rounded-xl border border-primary-200 bg-primary-50 px-4 py-2.5">
            <Clapperboard className="h-4 w-4 shrink-0 text-primary-600" />
            <span className="min-w-0 flex-1 text-sm text-primary-800">选了 {videos.length} 条短视频：中文字幕 + 小红书 / 视频号文案</span>
            <button type="button" onClick={() => void runBatch()} disabled={batching}
              className="inline-flex items-center gap-1 rounded-lg bg-primary-500 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-600 disabled:opacity-60">
              {batching && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 交给字幕 Agent
            </button>
          </div>
        )}

        <div className="mt-5 space-y-3">
          {queue.isLoading && (
            <div className="flex flex-col items-center gap-2 py-12 text-sm text-text-muted">
              <Loader2 className="h-5 w-5 animate-spin" /> 正在读频道…
            </div>
          )}
          {queue.isError && <div className="rounded-lg bg-error/5 px-4 py-3 text-sm text-error">清单没读出来：{queue.error.message}</div>}
          {queue.data && pending.length === 0 && (
            <div className="rounded-xl border border-dashed border-border px-4 py-10 text-center">
              <CheckCheck className="mx-auto h-7 w-7 text-success" />
              <p className="mt-2 text-sm text-text-primary">都处理完了</p>
              <p className="mt-0.5 text-xs text-text-muted">最近 {days} 天的新帖都发了或跳过了。</p>
            </div>
          )}
          {pending.map(item => (
            <RepostCard key={`${item.channel_id}-${item.thread_ts}`} item={item} onOpen={onOpen} onTranslate={onTranslate}
              selected={selected} onToggle={toggle} ran={ran} />
          ))}
        </div>

        {done.length > 0 && (
          <div className="mt-6">
            <button type="button" onClick={() => setShowDone(v => !v)}
              className="flex items-center gap-1 text-xs font-semibold text-text-muted hover:text-text-secondary">
              {showDone ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              已处理（发了 / 跳过 / 没有要发的）· {done.length}
            </button>
            {showDone && (
              <div className="mt-2 space-y-2">
                {done.map(item => (
                  <RepostCard key={`${item.channel_id}-${item.thread_ts}`} item={item} onOpen={onOpen} onTranslate={onTranslate}
                    selected={selected} onToggle={toggle} ran={ran} />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
