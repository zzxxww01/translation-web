import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, Check, Copy, Newspaper, X } from 'lucide-react';
import { apiClient } from '@/shared/api/client';
import { writeRichClipboard } from './copy';
import { pasteArticle, type Grant } from './pasteArticle';
import './wechatArticle.css';

interface Edition {
  state: 'translating' | 'repairing' | 'pending' | 'preparing' | 'retry' | 'blocked' | 'ready';
  processed: number;
  total: number;
  version?: string;
  html?: string;
}

type Props = { project: string; review?: string; output?: string; unsaved?: () => boolean };

async function renderEdition(data: Edition) {
  if (!data.html?.includes('data-latex')) return data;
  const { renderFormulas } = await import('./formulaRenderer');
  return { ...data, html: (await renderFormulas(data.html)).html };
}

function Reader({ path, params, close, unsaved }: {
  path: string; params: Record<string, string>; close: () => void; unsaved?: () => boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const [copied, setCopied] = useState(false);
  const result = useQuery({
    queryKey: ['wechat-preview', path, params],
    queryFn: () => apiClient.get<Edition>(path, { params: { ...params, full: true }, retry: false }).then(renderEdition),
    retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false, gcTime: 0,
    refetchInterval: q => ['pending', 'preparing', 'retry'].includes(q.state.data?.state ?? '') ? 5000 : false,
  });
  const edition = result.data;
  const ready = edition?.state === 'ready' && !!edition.html && !!edition.version;
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  async function copy() {
    if (!edition?.version || !edition.html || busy || stale) return;
    if (unsaved?.()) { setStatus('请先保存编辑中的段落，再审核更新后的排版。'); return; }
    const { html, version, total } = edition;
    setBusy(true); setStatus(''); setCopied(false);
    let checked = false;
    try {
      const content = apiClient.post<Grant>(path + '/copy', { version }, { params, retry: false }).then(grant => {
        const clip = pasteArticle(html, grant, version, total);
        checked = true;
        return clip;
      });
      // Preserve browser user activation. Clipboard promises reject if the revision changed.
      await writeRichClipboard(content);
      setCopied(true);
      setStatus('已复制。请粘贴到公众号正文，等待图片转存完成。');
    } catch {
      setStale(!checked);
      setStatus(checked ? '浏览器未允许复制，请允许访问剪贴板后重试。' : '排版可能已更新，请重新审核。');
    } finally {
      setBusy(false);
    }
  }

  const html = edition?.html?.replaceAll('<img ', '<img loading="lazy" referrerpolicy="no-referrer" ');
  return createPortal(
    <dialog ref={dialog} className="wx-reader" aria-label="微信公众号预览" onCancel={close}>
      <header>
        <div><Newspaper aria-hidden size={19} /><strong>公众号预览</strong></div>
        {ready && <small>{edition.total ? edition.total + ' 张图已处理' : '排版完成'}</small>}
        <button type="button" className="wx-x" onClick={close} aria-label="关闭预览"><X size={20} /></button>
      </header>
      {ready && !result.isFetching && !result.isError && !stale ?
        <iframe title="公众号图文终稿" sandbox="allow-same-origin"
          srcDoc={'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">' +
            '<style>body{margin:0 auto;max-width:650px;padding:24px 16px 48px;background:white}a{pointer-events:none}img{object-fit:contain}</style>' +
            '</head><body>' + html + '</body></html>'} />
        : <div className="wx-empty">
            {result.isError || stale ? '请重新读取最新排版' : edition?.state === 'blocked' ? '译稿需要核对，请查看项目。' :
              edition?.state === 'retry' ? '图片尚未齐全，后台正在重试。' : '正在读取公众号排版…'}
          </div>}
      <footer>
        <span role="status">{status || (edition?.total ? '复制包含全部配图，取图链接有效期 48 小时' : '保留标题和正文排版')}</span>
        {copied && <a className="wx-paste" href="https://mp.weixin.qq.com/" target="_blank" rel="noreferrer">
          前往公众号后台<ArrowUpRight size={15} />
        </a>}
        {result.isError || stale ?
          <button type="button" onClick={() => { setStale(false); setStatus(''); void result.refetch(); }}>重新读取</button> :
          <button type="button" onClick={copy} disabled={!ready || busy || result.isFetching}>
            {copied ? <Check size={16} /> : <Copy size={16} />}{busy ? '正在复制…' : copied ? '再次复制' : '复制公众号图文'}
          </button>}
      </footer>
    </dialog>, document.body,
  );
}

export function WechatArticle({ project, review, output, unsaved }: Props) {
  const path = '/wechat/articles/' + encodeURIComponent(project);
  const params: Record<string, string> = review && output ? { key: review, output } : {};
  const [open, show] = useState(false);
  const { data, isError, isFetching, refetch } = useQuery({
    queryKey: ['wechat-state', path, params],
    queryFn: () => apiClient.get<Edition>(path, { params, retry: false }),
    retry: false, refetchInterval: q => q.state.data?.state === 'ready' || q.state.error ? false : 12000,
  });
  if (isError && review && !open) return <button type="button" className="wx-open" disabled={isFetching}
    onClick={() => void refetch()}>{isFetching ? '正在读取排版…' : '重新读取公众号排版'}</button>;
  if ((!data?.state || data.state === 'translating') && !open)
    return review ? <span className="wx-progress">{data ? '译稿更新中' : '正在检查公众号排版…'}</span> : null;
  if (data?.state === 'repairing' && !open) {
    return <span className="wx-progress">Codex 6.3 Astra 补译润色中 · {data.total} 处</span>;
  }
  return <span className="wx-entry">
    {data?.state === 'ready' ?
      <button type="button" className="wx-open" onClick={() => show(true)}>
        <Newspaper size={16} aria-hidden />审核公众号图文{data.total > 0 && <span>{data.total} 张图</span>}
      </button> :
      <span className="wx-progress">{data?.state === 'blocked' ? '排版需核对译稿' : data?.state === 'retry'
        ? '公众号配图自动重试中' : '公众号排版中'}{data?.total ? ' · ' + data.processed + '/' + data.total + ' 张图' : ''}</span>}
    {open && <Reader path={path} params={params} close={() => show(false)} unsaved={unsaved} />}
  </span>;
}
