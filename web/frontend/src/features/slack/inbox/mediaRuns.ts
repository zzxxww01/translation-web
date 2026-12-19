import { ApiErrorWrapper } from '@/shared/api/client';
import { change, tool } from '@/features/leaf/api';
import type { MediaAction, MediaLink } from './mediaLinks';

/** 一次入队即持久化，取文件、启动和补记都在服务端继续。 */
export async function startMediaRun(link: MediaLink, action: MediaAction, channel: string, thread: string): Promise<string> {
  const { project } = await change({
    op: 'start', channel, thread, target: link.file_id ?? link.url, action, ...tool(action),
  });
  return project;
}

export function mediaRunError(error: unknown): string {
  return error instanceof ApiErrorWrapper && error.status === 401
    ? '请先登录 Agent'
    : `没能开始：${error instanceof Error ? error.message : '请重试'}`;
}
