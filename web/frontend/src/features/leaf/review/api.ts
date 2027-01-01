import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import { localProgress } from './localProgress';

export interface Proof {
  status: 'pending' | 'verified' | 'decision' | 'error';
  note: string;
  question?: string;
  options?: string[];
  changes?: string[];
  canUndo?: boolean;
  preferSummary?: boolean;
}

export interface ReviewSummary {
  id: string;
  version: string;
  title: string;
  kind: string;
  taskType?: string;
  channel: string;
  who: string;
  updated: number;
  state: 'ready' | 'check' | 'done' | 'working' | 'ignored';
  reason: string;
  progress: string;
  chars: number;
  manual: boolean;
  copied_at: number | null;
  slack_url: string;
  draft_id: string;
  blocked?: boolean;
  failed?: boolean;
  direct?: boolean;
  privateMessage?: boolean;
  selection?: string;
  completeOnly?: boolean;
  historyOnly?: boolean;
  shelved?: boolean;
  excerpt?: string;
  missingFiles?: number;
  platform?: string;
  requestUrl?: string;
  backfill?: boolean;
  historyPriority?: number;
  priority?: number;
  validUntil?: number;
  priorityLabel?: string;
  asset?: string;
  assetUrl?: string;
  topic?: string;
  due?: number;
  postedAt?: number;
  warnings?: string[];
  hasSuggestion?: boolean;
  hasSource?: boolean;
  extract?: boolean;
  editor?: { summary: string; focus: string; evidence: number[]; findings: string[] };
  revising?: boolean;
  hasRevision?: boolean;
  revisionError?: string;
  revisionNote?: string;
  revisionRequest?: string;
  canUndoRevision?: boolean;
  proof?: Proof | null;
}
export const displayTime = (at: number) =>
  at
    ? new Date(at * 1000).toLocaleString('zh-CN', {
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '';

export interface ReviewItem extends ReviewSummary {
  delivery?: Delivery;
  previousEdition?: Draft | null;
  materials?: {
    quote: string;
    files: { id: string; kind: 'image' | 'video' | 'audio'; name: string; size: number }[];
  };
  beforeProof?: Draft | null;
  source: string;
  body: string;
  stages: string[];
  checks: string[];
  warnings: string[];
  thread: { who: string; time: number; text: string }[];
  suggestion: string;
  revision?: Draft & { note: string; warnings: string[] };
}

export type MonthlySummary = {
  period: string;
  due: string;
  status: 'preparing' | 'due' | 'ready' | 'sent';
  missing: string[];
};

export interface Output {
  key: string;
  kind: 'article' | 'subtitle' | 'transcript' | 'reply';
  label: string;
  state: 'pending' | 'running' | 'ready' | 'retry' | 'attention' | 'failed';
  message: string;
  project?: string;
  job?: string;
  files?: string[];
  imageCount?: number;
}

export const preparing = (row: Followup) => row.state === 'open' && !!row.production?.length &&
  row.production.every(p => ['pending', 'running', 'retry'].includes(p.state));

export type ArchiveKind = 'translated' | 'saved' | 'restored' | 'library';
export interface Followup {
  historyOnly?: boolean;
  archiveKind?: ArchiveKind;
  sentProject?: string;
  originalTitle?: string;
  context?: { mine: boolean; at: number; text: string; author?: string; url: string }[];
  linkedId?: string;
  acknowledgedAt?: number;
  messageTs?: string;
  permalink?: string;
  production?: Output[];
  id: string;
  version: string;
  kind: 'dm' | 'channel' | 'article' | 'media' | 'other' | 'asset';
  state: 'open' | 'waiting' | 'done';
  title: string;
  note: string;
  draft: string;
  author: string;
  conversation: string;
  postedAt: number;
  direct?: boolean;
  url: string;
  reviewId?: string;
  resolvedBy?: 'manual' | 'reply' | 'withdrawn' | '';
  material?: {
    channel_id: string;
    thread_ts: string;
    articles?: import('@/features/slack/inbox/articleLinks').ArticleLink[];
    media?: import('@/features/slack/inbox/mediaLinks').MediaLink[];
  } | null;
}

export type ReadyClip = {
  sha: string; name: string; size: number; width: number; height: number; seconds: number; dual: boolean;
};
export interface Delivery {
  collection?: 'social';
  pack?: { sha: string; count: number; kind: 'subtitle' | 'pictures'; sets?: string[][];
    readyClips?: number; cuts?: Record<string, ReadyClip> };
  titleStamp: string;
  bodyStamp: string;
  mediaStamp: string;
  imageCount: number;
  origin: string;
  screens: { id: string; at: number }[];
  note?: string;
  aliases?: string[];
  original?: string;
  extraLinks?: string[];
}
export type Platform = 'xhs' | 'wechat' | 'other' | 'slack';
export type Step = 'media' | 'body' | 'title' | 'reply' | 'published' | 'later' | 'view';
export type Usage = Partial<Record<Platform, Partial<Record<Step, { stamp: string; at: number }>>>>;
export interface Layout {
  state: string;
  version?: string;
  heading?: string;
  original?: string;
  titleStamp?: string;
  bodyStamp?: string;
  imageCount?: number;
}
export interface Supplement {
  project: string;
  title: string;
  model: string;
  version: string;
  patches: { source: string; text: string }[];
  galleries?: { position: number; figures: string[] }[];
}
export interface DeliveryWorkspace {
  owner: string;
  posts: Record<string, Delivery>;
  layouts?: Record<string, Layout>;
  articles: Followup[];
  supplements?: Supplement[];
  usage: Record<string, Usage>;
  unavailable?: boolean;
}
export interface ReviewBoard {
  workspace?: DeliveryWorkspace;
  followups?: Followup[];
  monthly?: MonthlySummary | null;
  items: ReviewSummary[];
  enabled: boolean;
  sync: {
    conversations: number;
    history_complete: number;
    threads: number;
    threads_complete: number;
    gaps: number;
    last_sync: number;
    recent_sync?: number;
    recent_delayed?: boolean;
    retry_after: number;
    error: string;
    legacy_pending?: number;
    legacy_unavailable?: number;
  };
}

export type Format = 'body' | 'both' | 'title';
export type ReviewOp =
  | 'edit'
  | 'copy'
  | 'reopen'
  | 'resolve'
  | 'retry'
  | 'retry_proof'
  | 'undo_proof'
  | 'ignore'
  | 'adopt'
  | 'restore'
  | 'rewrite'
  | 'accept_revision'
  | 'dismiss_revision'
  | 'undo_revision';
export type Draft = Pick<ReviewItem, 'title' | 'body'>;
const path = (id: string) => '/review/' + encodeURIComponent(id);
export const boardKey = ['review-board'];
export const detailKey = (id: string, version: string) => ['review-detail', id, version];
export function markFollowup(item: Followup) {
  return apiClient.post<Followup>(
    '/review/followups/' + encodeURIComponent(item.id),
    { version: item.version, done: item.state !== 'done' },
    { retry: false },
  );
}
// Only adapt stored interface notices. The source, translation and version must stay unchanged.
function notice(text: string) {
  return text
    ?.replace('，请核对后在旧工作台解除暂停', '')
    .replace('旧工作台的译文已变化', '原译稿有更新')
    .replace('已保留旧工作台选中的译稿', '已保留此前选中的译稿');
}
const summary = <T extends ReviewSummary>(item: T): T => ({
  ...item,
  reason: notice(item.reason),
  warnings: item.warnings?.map(notice),
});
const detail = (item: ReviewItem) => ({ ...summary(item), checks: item.checks?.map(notice) });
export const loadBoard = async (signal: AbortSignal) => {
  const board = await apiClient.get<ReviewBoard>('/review', { retry: false, signal });
  if (!board.enabled && board.workspace?.owner === 'local') {
    const articles = [...(board.followups ?? []), ...board.workspace.articles];
    board.workspace.usage = Object.fromEntries(articles.map(a => [a.id, localProgress(a.id)]));
  }
  return { ...board, items: board.items.map(summary) };
};
export const loadItem = (id: string, signal?: AbortSignal) =>
  apiClient.get<ReviewItem>(path(id), { retry: false, signal }).then(detail);
export const updateItem = (item: ReviewItem, op: ReviewOp, draft?: Draft | { instruction: string }) =>
  apiClient
    .post<ReviewItem>(path(item.id), { op, version: item.version, ...draft }, { retry: false })
    .then(detail);

export class CopyFailure extends Error {
  constructor(public text: string) {
    super('浏览器未允许复制，审核状态未改变');
  }
}
export const copyText = (item: Draft, format: Format) =>
  format === 'title' ? item.title : format === 'both' ? item.title + '\n\n' + item.body : item.body;

export function canCopyDraft(item: ReviewItem) {
  return (
    !item.blocked &&
    !(item.completeOnly && item.missingFiles) &&
    !item.revising &&
    !item.hasRevision &&
    !item.revision &&
    (item.state === 'done' ||
      (item.state === 'ready' &&
        !item.failed &&
        !item.suggestion &&
        (!item.proof || item.proof.status === 'verified'))) &&
    !!item.body.trim()
  );
}

export async function writeValidated(
  text: string,
  validate: Promise<unknown>,
  clipboard: Pick<Clipboard, 'writeText'> & Partial<Pick<Clipboard, 'write'>> = navigator.clipboard,
) {
  // WebKit requires write() in the original click, but accepts a promise for the data.
  if (clipboard?.write && typeof ClipboardItem !== 'undefined') {
    const content = validate.then(() => new Blob([text], { type: 'text/plain' }));
    void content.catch(() => {}); // Some browsers reject write before consuming the blob.
    try {
      await clipboard.write([new ClipboardItem({ 'text/plain': content })]);
    } catch {
      await validate;
      throw new CopyFailure(text);
    }
    await validate;
  } else {
    await validate;
    try {
      await clipboard.writeText(text);
    } catch {
      throw new CopyFailure(text);
    }
  }
}

/** Re-read before touching the clipboard. The POST checks the same token again. */
export async function confirmCopy(
  item: ReviewItem,
  format: Format,
  clipboard: Pick<Clipboard, 'writeText'> & Partial<Pick<Clipboard, 'write'>> = navigator.clipboard,
) {
  if (!canCopyDraft(item)) throw new ApiErrorWrapper('译稿尚不能复制，请等待处理完成', 409);
  const text = copyText(item, format);
  const validate = loadItem(item.id).then((latest) => {
    if (
      latest.version !== item.version ||
      !canCopyDraft(latest) ||
      latest.state !== item.state ||
      copyText(latest, format) !== text
    ) {
      throw new ApiErrorWrapper('译稿已变化，请重新核对后复制', 409);
    }
    return latest;
  });

  await writeValidated(text, validate, clipboard);
  if (format === 'title' || item.state === 'done') return item;
  try {
    return await updateItem(item, 'copy');
  } catch (err) {
    throw new ApiErrorWrapper(
      '文字已写入剪贴板，但审核记录未确认，请重新核对。' + (err instanceof Error ? err.message : ''),
      err instanceof ApiErrorWrapper ? err.status : undefined,
    );
  }
}
