import type { ArticleLookupItem } from '@/features/substack/api';
import type { SlackMessage } from './types';

export interface ArticleLink {
  url: string;
  /** 按钮上显示的短名：链接文字或路径最后一段 */
  label: string;
}

/**
 * 能导入长文翻译的文章链接：SemiAnalysis 自己的域名（newsletter.semianalysis.com/p/…、semianalysis.com/2025/…）
 * 和 Substack 文章（xxx.substack.com/p/…、open.substack.com/pub/xxx/p/…）。只看路径，不判断付费墙。
 */
export function isArticleUrl(raw: string): boolean {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return false;
  const host = url.hostname.toLowerCase();
  const path = url.pathname.replace(/\/+$/, '');
  if (host === 'substack.com' || host.endsWith('.substack.com')) return /\/p\/[^/]+$/.test(path);
  if (host === 'semianalysis.com' || host.endsWith('.semianalysis.com')) {
    if (/\/p\/[^/]+$/.test(path)) return true;
    // WordPress 式文章地址：/2025/11/18/slug
    return /^\/\d{4}\/\d{2}\/\d{2}\/[^/]+$/.test(path);
  }
  return false;
}

/** 去掉 query / fragment / 末尾斜杠，同一篇只留一个 */
function articleKey(raw: string): string {
  const url = new URL(raw);
  return `${url.hostname.toLowerCase()}${url.pathname.replace(/\/+$/, '')}`;
}

function labelFor(url: string, text: string): string {
  const trimmed = (text || '').trim();
  if (trimmed && trimmed !== url && !/^https?:\/\//.test(trimmed)) return trimmed;
  const slug = new URL(url).pathname.replace(/\/+$/, '').split('/').pop() || url;
  return decodeURIComponent(slug).replace(/-/g, ' ');
}

/** thread 里出现过的文章链接（正文链接 + 链接预览卡片），按出现顺序去重。 */
export function findArticleLinks(messages: SlackMessage[]): ArticleLink[] {
  const seen = new Map<string, ArticleLink>();
  const add = (url: string | undefined, text: string) => {
    if (!url || !isArticleUrl(url)) return;
    const key = articleKey(url);
    const existing = seen.get(key);
    // 预览卡片的标题比裸链接好认，后来的标题覆盖裸链接名
    if (existing) {
      if (text.trim() && existing.label === labelFor(existing.url, '')) existing.label = labelFor(url, text);
      return;
    }
    seen.set(key, { url, label: labelFor(url, text) });
  };
  for (const message of messages) {
    for (const segment of message.segments ?? []) {
      if (segment.type === 'link') add(segment.url, segment.text);
    }
    for (const attachment of message.attachments ?? []) add(attachment.title_link, attachment.title);
  }
  return [...seen.values()];
}

/** 导入过的文章在按钮上显示到哪一步了 */
export function articleStateLabel(item: ArticleLookupItem): string {
  switch (item.status) {
    case 'awaiting_terms': return '等你确认术语';
    case 'translating': return `翻译中 ${item.progress}%`;
    case 'partial': return `翻了 ${item.progress}%`;
    case 'translated': return '已翻完';
    case 'sent': return '已发送';
    default: return '已导入';
  }
}
