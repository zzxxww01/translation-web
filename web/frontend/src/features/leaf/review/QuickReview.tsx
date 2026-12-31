import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUpRight, ChevronRight, Copy, Download, Film, Image, Repeat2, RotateCw } from 'lucide-react';
import { DeskLink } from '@/components/layout/DeskLinks';
import { toast } from 'sonner';
import { boardKey, canCopyDraft, detailKey, loadItem, type Format, type ReviewItem, type ReviewSummary } from './api';
import './quickReview.css';

export type QuickActions = {
  busy: boolean;
  include: boolean;
  setInclude: (value: boolean) => void;
  copy: (item: ReviewItem, format: Format) => void;
  shelve: (item: ReviewItem) => void;
};
const path = (id: string) => '/api/slack-inbox/files/' + encodeURIComponent(id);

export function Materials({ item }: { item: ReviewItem }) {
  const [pending, wait] = useState(false);
  const [unavailable, failed] = useState<string[]>([]);
  if (item.blocked || !item.materials) return null;
  const { files, quote } = item.materials;
  const images = files.filter(f => f.kind === 'image');
  const preview = (id: string) => path(id) + (item.completeOnly ? '?v=' + encodeURIComponent(item.version) : '');
  const media = files.find(f => f.kind !== 'image');
  if (!images.length && !media && !quote) return null;
  async function download() {
    if (pending) return;
    wait(true);
    try {
      const result = await fetch('/api/review/' + encodeURIComponent(item.id) + '/images?version=' +
        encodeURIComponent(item.version), { cache: 'no-store' });
      if (!result.ok || !result.headers.get('content-type')?.startsWith('application/zip')) {
        toast.error(result.status === 409 ? '配图已更新，请重新打开终稿' : '未能打包，请重试或逐张下载');
        return;
      }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(await result.blob());
      a.download = (item.title.replace(/[^\p{L}\p{N} -]/gu, '').slice(0, 56) || 'Leaf') + '-配图.zip';
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    } catch {
      toast.error('未能打包，请重试或逐张下载');
    } finally {
      wait(false);
    }
  }
  return (
    <div className="qv-assets" aria-label="原帖和素材">
      {quote && <a href={quote} target="_blank" rel="noreferrer"><Repeat2 />引用原帖 <ArrowUpRight /></a>}
      {media && <a href={path(media.id) + '?download=true'} download>
        <Film />对照原{media.kind === 'audio' ? '音频' : '片（无新增字幕）'}{media.size > 0 ? ' · ' + (media.size / 1048576).toFixed(1) + ' MB' : ''}
      </a>}
      {!!images.length && (
        <div className="qv-images">
          {images.map((f, index) => (
            <a key={f.id} href={preview(f.id)} target="_blank" rel="noreferrer"
              aria-label={'预览配图 ' + (index + 1)} title={f.name}>
              {unavailable.includes(f.id) ? <Image /> :
                <img alt="" loading="lazy" src={preview(f.id)} onError={() => failed(ids => [...ids, f.id])} />}
              <span>{index + 1}</span>
            </a>
          ))}
        </div>
      )}
      {images.length === 1 && <a href={path(images[0].id) + '?download=true&v=' + encodeURIComponent(item.version)} download><Download />下载配图</a>}
      {images.length > 1 && (
        <button disabled={pending} onClick={download}>
          <Download />{pending ? '打包中…' : '打包下载 ' + images.length + ' 张'}
        </button>
      )}
      {unavailable.length > 0 && <small>部分预览不可用，可打开原讨论</small>}
    </div>
  );
}

export function QuickReview({ task, actions, open }: {
  task: ReviewSummary; actions: QuickActions; open: () => void;
}) {
  const client = useQueryClient();
  const { data: item, isError, refetch } = useQuery({
    queryKey: detailKey(task.id, task.version),
    queryFn: ({ signal }) => loadItem(task.id, signal),
    retry: false, staleTime: 10000, gcTime: 60000,
  });
  const { include, busy, copy, setInclude, shelve } = actions;
  if (isError || (item && (item.version !== task.version || item.state !== 'ready' || !canCopyDraft(item)))) {
    return (
      <div className="qv-status" role="alert">
        暂时无法确认最新终稿
        <button onClick={() => { void client.invalidateQueries({ queryKey: boardKey }); void refetch(); }}>
          <RotateCw />重新读取
        </button>
        <button onClick={open}>查看详情</button>
      </div>
    );
  }
  if (!item) return <div className="qv-status" role="status">正在读取终稿…</div>;
  return (
    <div className="qv-panel">
      <div className="qv-final">{item.body}</div>
      <Materials item={item} />
      {item.source && <details className="qv-original">
        <summary>对照原文</summary><p>{item.source}</p>
      </details>}
      <div className="qv-controls">
        {item.slack_url?.startsWith('/slack?') &&
          <DeskLink to={item.slack_url}>原讨论 <ChevronRight /></DeskLink>}
        {item.completeOnly && <button disabled={busy} onClick={() => shelve(item)}>
          {item.taskType === '内部提醒' ? '收起提醒' : '暂不发'}
        </button>}
        <button disabled={busy || !item.title} onClick={() => copy(item, 'title')}>复制标题</button>
        <label>
          <input type="checkbox" checked={include} disabled={busy || !item.title} onChange={e => setInclude(e.target.checked)} />
          带标题
        </label>
        <button className="qv-copy" disabled={busy} onClick={() => copy(item, include ? 'both' : 'body')}>
          <Copy />确认并复制{include ? '全文' : '正文'}
        </button>
      </div>
    </div>
  );
}
