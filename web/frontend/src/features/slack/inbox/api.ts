import { apiClient } from '@/shared/api/client';
import { API_BASE } from '@/shared/constants';
import type {
  SlackAgentContext, SlackConversationList, SlackMessagePage, SlackReplies, SlackStatus, SlackThread,
  SlackThreadSummary, SlackActivityItem, SlackTodos, SlackSettings, DmReplyState, RepostQueue,
} from './types';
import type { MediaAction } from './mediaLinks';

// Slack 完全只读：查询、导出、保存凭证；「标记已读」只写翻译服务本地，不碰 Slack
export interface MediaRunRecord {
  run_id: string;
  action: MediaAction;
  /** 链接，或 Slack 文件 id */
  target: string;
  label: string;
  at: number;
}

export const slackInboxApi = {
  status: () => apiClient.get<SlackStatus>('/slack-inbox/status', { retry: false }),

  /** 这个 thread 里开过的字幕 / 播客 Agent 任务 */
  mediaRuns: (channelId: string, threadTs: string) =>
    apiClient.get<{ runs: MediaRunRecord[] }>(`/slack-inbox/conversations/${channelId}/threads/${threadTs}/media-runs`),

  addMediaRun: (channelId: string, threadTs: string, record: Omit<MediaRunRecord, 'at'>) =>
    apiClient.post<{ runs: MediaRunRecord[] }>(
      `/slack-inbox/conversations/${channelId}/threads/${threadTs}/media-runs`, record, { retry: false }),

  saveCredentials: (data: { token: string; cookie_d: string }) =>
    apiClient.put<SlackStatus>('/slack-inbox/credentials', data, { retry: false }),

  conversations: (refresh = false) =>
    apiClient.get<SlackConversationList>('/slack-inbox/conversations', {
      params: refresh ? { refresh: true } : undefined,
    }),

  messages: (channelId: string, cursor?: string, at?: string) =>
    apiClient.get<SlackMessagePage>(`/slack-inbox/conversations/${channelId}/messages`, {
      params: cursor ? { limit: 50, cursor } : at ? { limit: 50, at } : { limit: 50 },
    }),

  replies: (channelId: string, threadTs: string) =>
    apiClient.get<SlackReplies>(`/slack-inbox/conversations/${channelId}/replies/${threadTs}`),

  threads: () => apiClient.get<{ threads: SlackThread[] }>('/slack-inbox/threads'),

  activity: () => apiClient.get<{ items: SlackActivityItem[] }>('/slack-inbox/activity'),

  channelThreads: (channelId: string) =>
    apiClient.get<{ threads: SlackThread[] }>(`/slack-inbox/conversations/${channelId}/threads`),

  markRead: (channelId: string, ts: string) =>
    apiClient.post<{ ok: boolean; marked: boolean }>(`/slack-inbox/conversations/${channelId}/mark`, { ts }, { retry: false }),

  /** 全部标为已读：只记在翻译服务本地 */
  markAllRead: (items?: { channel_id: string; ts: string; thread_ts: string | null }[]) =>
    apiClient.post<{ ok: boolean; marked: number }>('/slack-inbox/mark-all', items ? { items } : {}, { retry: false }),

  markThreadRead: (channelId: string, threadTs: string, ts: string) =>
    apiClient.post<{ ok: boolean; marked: boolean }>(
      `/slack-inbox/conversations/${channelId}/threads/${threadTs}/mark`, { ts }, { retry: false }
    ),

  agentContext: (channelId: string, threadTs?: string) =>
    apiClient.get<SlackAgentContext>(`/slack-inbox/conversations/${channelId}/agent-context`, {
      params: threadTs ? { thread_ts: threadTs } : undefined,
    }),

  // 轻量 AI（后端按内容缓存）：逐条中文（context 是 thread 根帖，只帮理解）、thread 摘要、我的待办
  translate: (texts: string[], context?: string | null) =>
    apiClient.post<{ translations: (string | null)[] }>(
      '/slack-inbox/ai/translate', { texts, context: context || null }, { retry: false, timeout: 180_000 }
    ),


  threadSummary: (channelId: string, threadTs: string) =>
    apiClient.get<SlackThreadSummary>(`/slack-inbox/conversations/${channelId}/threads/${threadTs}/summary`, {
      retry: false, timeout: 180_000,
    }),

  todos: () => apiClient.get<SlackTodos>('/slack-inbox/todos', { retry: false, timeout: 180_000 }),

  settings: () => apiClient.get<SlackSettings>('/slack-inbox/settings'),
  /** 「待搬运」清单（接口在翻译稿下面：状态主要来自翻译稿） */
  repostQueue: (days = 3) => apiClient.get<RepostQueue>('/post-drafts/repost-queue', { params: { days }, retry: false }),
  setRepostSkipped: (channelId: string, threadTs: string, skipped: boolean) =>
    apiClient.put<{ ok: boolean; skipped: boolean }>(`/post-drafts/repost-queue/${channelId}/${threadTs}/skip`, { skipped }, { retry: false }),
  saveSettings: (data: Partial<SlackSettings>) => apiClient.put<SlackSettings>('/slack-inbox/settings', data, { retry: false }),

  replyState: (channelId: string) =>
    apiClient.get<{ state: DmReplyState | null }>(`/slack-inbox/conversations/${channelId}/reply-state`),
  saveReplyState: (channelId: string, state: DmReplyState) =>
    apiClient.put<{ ok: boolean }>(`/slack-inbox/conversations/${channelId}/reply-state`, { state }, { retry: false }),


  exportUrl: (channelId: string, format: 'md' | 'json') =>
    `${API_BASE}/slack-inbox/conversations/${channelId}/export?format=${format}`,
};
