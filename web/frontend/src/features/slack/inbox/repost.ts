import type { MediaLink } from './mediaLinks';
import type { RepostItem, RepostState, RepostSuggestion } from './types';

export const REPOST_STATE: Record<RepostState, { label: string; tone: string }> = {
  waiting: { label: '等作者贴完', tone: 'bg-bg-hover text-text-muted' },
  queued: { label: '排队翻译', tone: 'bg-bg-hover text-text-secondary' },
  running: { label: '正在翻', tone: 'bg-primary-50 text-primary-700' },
  ready: { label: '翻好了', tone: 'bg-primary-500 text-white' },
  failed: { label: '没翻出来', tone: 'bg-error/10 text-error' },
  no_post: { label: '没有要发的', tone: 'bg-bg-hover text-text-muted' },
  sent: { label: '已发', tone: 'bg-success/10 text-success' },
  skipped: { label: '跳过了', tone: 'bg-bg-hover text-text-muted' },
};

export const SUGGESTION: Record<RepostSuggestion['verdict'], { label: string; tone: string }> = {
  post: { label: '建议发', tone: 'bg-success/10 text-success' },
  english: { label: '发英文原文就行', tone: 'bg-amber-100 text-amber-800' },
  skip: { label: '不建议搬', tone: 'bg-bg-hover text-text-secondary' },
};

export interface ShortVideo {
  channelId: string;
  threadTs: string;
  link: MediaLink;
}

/** 勾选了、还没开过任务的 Slack 视频文件，按清单顺序 */
export function batchShortVideos(items: RepostItem[], selected: Set<string>, ran: Set<string>): ShortVideo[] {
  const out: ShortVideo[] = [];
  const seen = new Set(ran);
  for (const item of items) {
    for (const link of item.media_links) {
      if (link.kind !== 'video' || !link.file_id || !selected.has(link.file_id) || seen.has(link.file_id)) continue;
      seen.add(link.file_id);
      out.push({ channelId: item.channel_id, threadTs: item.thread_ts, link });
    }
  }
  return out;
}
