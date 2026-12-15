import { ApiErrorWrapper } from '@/shared/api/client';
import { AUTO_REPLY_MINUTES, startRun } from '@/features/skills/api';
import { slackInboxApi } from './api';
import { mediaTask, type MediaAction, type MediaLink } from './mediaLinks';

/** Slack 里直接传的文件：先从翻译服务拿下来，再作为附件交给 Agent */
async function slackFile(link: MediaLink): Promise<File> {
  const response = await fetch(`/api/slack-inbox/files/${link.file_id}?download=true`);
  if (!response.ok) throw new Error(`没拿到 Slack 里的文件（${response.status}）`);
  const blob = await response.blob();
  return new File([blob], link.label || `${link.file_id}`, { type: blob.type });
}

/** 开一个字幕 / 播客任务并记到 thread 上（批量加字幕也用）。返回 Claude 页任务 id。 */
export async function startMediaRun(link: MediaLink, action: MediaAction, channelId: string, threadTs: string): Promise<string> {
  const task = mediaTask(link, action);
  const files = link.file_id ? [await slackFile(link)] : [];
  const run = await startRun({ ...task, files, autoReplyMinutes: AUTO_REPLY_MINUTES });
  try {
    await slackInboxApi.addMediaRun(channelId, threadTs, {
      run_id: run.id, action, target: link.url ?? link.file_id ?? '', label: link.label,
    });
  } catch {
    // 记不上只影响 Slack 里显示进度，任务已经开了
  }
  return run.id;
}

export function mediaRunError(error: unknown): string {
  return error instanceof ApiErrorWrapper && error.status === 401
    ? '先去 Claude 页登录一次（只需一次）'
    : `没能开始：${error instanceof Error ? error.message : '请重试'}`;
}

