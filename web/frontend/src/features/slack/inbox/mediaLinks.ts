import type { RunMeta } from '@/features/skills/types';
import type { SlackMessage } from './types';

/** video = YouTube 链接或 Slack 里传的视频文件；podcast = 播客单集链接；audio = Slack 里传的音频文件 */
export type MediaKind = 'video' | 'podcast' | 'audio';
/** short：Slack 里传的竖版短视频，只要中文字幕 + 小红书 / 视频号文案（2026-12-15 运营组要把 SignalPop reels 转中文） */
export type MediaAction = 'short' | 'subtitle' | 'transcript' | 'podcast';

export interface MediaLink {
  kind: MediaKind;
  /** 链接；Slack 文件没有 */
  url?: string;
  /** Slack 里直接传的文件 */
  file_id?: string;
  label: string;
}

/** 视频 / 播客链接（和后端 slack_inbox.media_kind 同一规则） */
export function mediaKind(raw: string): 'video' | 'podcast' | null {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
  const host = url.hostname.toLowerCase().replace(/^www\./, '').replace(/^m\./, '');
  const path = url.pathname.replace(/\/+$/, '');
  if (host === 'youtube.com' || host === 'music.youtube.com') {
    if (path === '/watch' && url.searchParams.get('v')) return 'video';
    return /^\/(shorts|live)\/[\w-]{6,}$/.test(path) ? 'video' : null;
  }
  if (host === 'youtu.be') return /^\/[\w-]{6,}$/.test(path) ? 'video' : null;
  if (host === 'podcasts.apple.com') return /\/id\d+$/.test(path) && url.searchParams.get('i') ? 'podcast' : null;
  if (host === 'open.spotify.com') return /^(\/intl-[a-z-]+)?\/episode\/\w+$/.test(path) ? 'podcast' : null;
  if (host === 'xiaoyuzhoufm.com') return /^\/episode\/\w+$/.test(path) ? 'podcast' : null;
  return null;
}

/** thread 里的视频 / 播客链接和直接传的音视频文件，按出现顺序去重 */
export function findMediaLinks(messages: SlackMessage[]): MediaLink[] {
  const found = new Map<string, MediaLink>();
  const addUrl = (url: string | undefined, text: string) => {
    const kind = url ? mediaKind(url) : null;
    if (!url || !kind) return;
    const parsed = new URL(url);
    const key = `${parsed.hostname.toLowerCase()}${parsed.pathname.replace(/\/+$/, '')}?${parsed.search}`;
    const label = text.trim() && text.trim() !== url && !/^https?:\/\//.test(text.trim()) ? text.trim() : '';
    const existing = found.get(key);
    if (existing) {
      if (label && existing.label === defaultLabel(existing.kind)) existing.label = label;
      return;
    }
    found.set(key, { kind, url, label: label || defaultLabel(kind) });
  };
  for (const message of messages) {
    for (const segment of message.segments ?? []) if (segment.type === 'link') addUrl(segment.url, segment.text);
    for (const attachment of message.attachments ?? []) addUrl(attachment.title_link, attachment.title);
    for (const file of message.files ?? []) {
      const kind = file.mimetype?.startsWith('video/') ? 'video' : file.mimetype?.startsWith('audio/') ? 'audio' : null;
      if (kind && !found.has(file.id)) found.set(file.id, { kind, file_id: file.id, label: file.name || file.id });
    }
  }
  return [...found.values()];
}

function defaultLabel(kind: MediaKind): string {
  return kind === 'video' ? 'YouTube 视频' : '播客单集';
}

/** 每种素材给哪些按钮：Slack 里传的视频多是要发小红书 / 视频号的短视频，默认中文字幕 + 文案，也可中英字幕；
 * YouTube 视频加中英字幕或做中文播客；播客 / 音频出双语文稿或做中文播客 */
export function actionsFor(link: Pick<MediaLink, 'kind' | 'file_id'>): MediaAction[] {
  if (link.kind === 'video') return link.file_id ? ['short', 'subtitle'] : ['subtitle', 'podcast'];
  return ['transcript', 'podcast'];
}

export const ACTION_LABEL: Record<MediaAction, string> = {
  short: '中文字幕+文案',
  subtitle: '加中英字幕',
  transcript: '双语文稿',
  podcast: '做中文播客',
};

/** 交给哪个 skill、怎么说：链接写进消息，Slack 文件作为附件 */
export function mediaTask(link: MediaLink, action: MediaAction): { skill: string; message: string; title: string } {
  const what = link.url ? `：${link.url}` : '（见附件）';
  switch (action) {
    case 'short':
      return {
        skill: 'video-bilingual-subber',
        message: `这是要发小红书和视频号的竖版短视频：只要中文字幕（不要英文），烧进视频；`
          + `再按视频内容写小红书和视频号各一份标题、正文和话题标签${what}`,
        title: `短视频：${link.label}`,
      };
    case 'subtitle':
      return { skill: 'video-bilingual-subber', message: `给这个视频加中英双语字幕，烧进视频${what}`, title: `字幕：${link.label}` };
    case 'transcript':
      return { skill: 'video-bilingual-subber', message: `只要中英双语文稿，不用烧进视频${what}`, title: `双语文稿：${link.label}` };
    default:
      return { skill: 'podcast-cn-dubber', message: `把这期做成中文版播客${what}`, title: `中文播客：${link.label}` };
  }
}

/** Claude 页任务现在到哪一步了 */
export function runStateLabel(run: RunMeta | null | undefined): { text: string; tone: 'busy' | 'wait' | 'done' | 'error' } {
  if (!run) return { text: '对话已删除', tone: 'error' };
  if (run.error?.includes('已停止')) return { text: '已取消', tone: 'error' };
  if (run.status === 'error' || run.result_ok === false) return { text: '出错了', tone: 'error' };
  if (run.status === 'queued') return { text: '排队中', tone: 'busy' };
  if (run.status === 'running' || run.busy) return { text: '进行中', tone: 'busy' };
  if (run.awaiting_reply || run.status === 'waiting') return { text: '等你确认', tone: 'wait' };
  return { text: '待核验成品', tone: 'wait' };
}
