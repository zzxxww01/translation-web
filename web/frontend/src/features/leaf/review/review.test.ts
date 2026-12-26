import { expect, it, vi, afterEach } from 'vitest';
import { apiClient } from '@/shared/api/client';
import { confirmCopy, type ReviewItem } from './api';

const item = {
  id: 'a',
  version: 'v1',
  state: 'ready',
  title: '标题',
  body: '第一段\n\n第二段',
} as ReviewItem;

afterEach(() => {
  vi.restoreAllMocks();
});

it('checks the latest version, writes only the body and only then confirms', async () => {
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue(item);
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ ...item, state: 'done' });
  const writeText = vi.fn(async () => {
    expect(post).not.toHaveBeenCalled();
  });
  await confirmCopy(item, 'body', { writeText });
  expect(get).toHaveBeenCalledWith('/review/a', expect.anything());
  expect(writeText).toHaveBeenCalledWith(item.body);
  expect(post).toHaveBeenCalledWith('/review/a', { op: 'copy', version: 'v1' }, expect.anything());
});

it('leaves the review open on clipboard failure and retains the requested format', async () => {
  vi.spyOn(apiClient, 'get').mockResolvedValue(item);
  const post = vi.spyOn(apiClient, 'post');
  const writeText = vi.fn().mockRejectedValue(new Error('denied'));
  await expect(confirmCopy(item, 'both', { writeText })).rejects.toMatchObject({
    text: item.title + '\n\n' + item.body,
  });
  expect(post).not.toHaveBeenCalled();
});

it.each([
  { version: 'v2' },
  { blocked: true },
  { state: 'check' },
  { revising: true },
  { hasRevision: true },
  { proof: { status: 'pending', note: '' } },
  { proof: { status: 'decision', note: '' } },
  { proof: { status: 'error', note: '' } },
])('blocks changed or unsafe copies (%j)', async (change) => {
  vi.spyOn(apiClient, 'get').mockResolvedValue({ ...item, ...change });
  const post = vi.spyOn(apiClient, 'post');
  const writeText = vi.fn();
  await expect(confirmCopy(item, 'body', { writeText })).rejects.toMatchObject({ status: 409 });
  expect(writeText).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});

it('copies a title without confirming and lets a completed review be copied again', async () => {
  const done = { ...item, state: 'done' as const };
  const get = vi.spyOn(apiClient, 'get').mockResolvedValueOnce(item).mockResolvedValueOnce(done);
  const post = vi.spyOn(apiClient, 'post').mockResolvedValue(done);
  const writeText = vi.fn().mockResolvedValue(undefined);
  await confirmCopy(item, 'title', { writeText });
  expect(writeText).toHaveBeenCalledWith('标题');
  expect(post).not.toHaveBeenCalled();
  await confirmCopy(done, 'both', { writeText });
  expect(writeText).toHaveBeenLastCalledWith('标题\n\n第一段\n\n第二段');
  expect(get).toHaveBeenCalledTimes(2);
});
