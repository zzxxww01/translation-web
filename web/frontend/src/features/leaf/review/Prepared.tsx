import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, Check, Copy, Download } from 'lucide-react';
import { Link } from 'react-router-dom';
import { apiClient } from '@/shared/api/client';
import { copyFullText, markdownToHtml } from '@/features/articles/lib/exporting';
import { WechatArticle } from '@/features/wechat/WechatArticle';
import { CopyFailure, writeValidated, type Output } from './api';

type TextResult = { text: string; version: string };

export function Prepared({ id, output }: { id: string; output: Output }) {
  const [open, toggle] = useState(false);
  const [notice, report] = useState('');
  const [busy, wait] = useState(false);
  const path = '/review/followups/' + encodeURIComponent(id) + '/result/' + encodeURIComponent(output.key);
  const read = () => apiClient.get<TextResult>(path, { retry: false });
  const ready = output.state === 'ready';
  const result = useQuery({
    queryKey: ['review-output', id, output.key], queryFn: read, enabled: open && ready, retry: false,
    refetchOnWindowFocus: false, gcTime: 60000,
  });
  const { project, job, files, message, kind } = output;
  const article = kind === 'article' && id.startsWith('sa-');
  const html = useMemo(() => article && open && result.data
    ? markdownToHtml(result.data.text).replaceAll('<img ', '<img loading="lazy" referrerpolicy="no-referrer" ')
    : '', [article, open, result.data]);
  const projectPath = project && (kind === 'article' ? '/articles/' : '/media?p=') + encodeURIComponent(project);
  async function copy() {
    const current = result.data;
    if (!current || busy) return;
    wait(true);
    try {
      const validated = read().then(latest => {
        if (latest.version !== current.version || latest.text !== current.text) throw new Error();
      });
      if (article) {
        try {
          await copyFullText(validated.then(() => current.text));
        } catch {
          await validated;
          throw new CopyFailure(current.text);
        }
      } else await writeValidated(current.text, validated);
      report('已复制，尚未发送');
    } catch (e) {
      if (e instanceof CopyFailure) report('请选中终稿手动复制');
      else {
        report('成品可能已更新，请重新审核');
        void result.refetch();
      }
    } finally {
      wait(false);
    }
  }
  return (
    <div className="wk-output" data-status={output.state}>
      <div>
        {ready && project && kind === 'article' &&
          <WechatArticle project={project} review={id} output={output.key} />}
        {ready ? <button aria-expanded={open} onClick={() => { toggle(!open); report(''); }}>
          <Check />{open ? '收起终稿' : kind === 'article' ? '查看译文' : message}
        </button> : <span>{kind === 'reply' && output.state === 'pending' ? '正在拟回复' : message}</span>}
        {kind !== 'reply' && <small title={output.label}>{output.label}</small>}
        {projectPath && <Link to={projectPath}>{ready ? '查看项目' : '查看进度'}<ArrowUpRight /></Link>}
        {ready && project && job && files?.map(f => (
          <a key={f} href={'/api/leaf/exports/' + [project, job, f].map(encodeURIComponent).join('/')} download>
            <Download />{f}
          </a>
        ))}
      </div>
      {ready && open && (result.isError ?
        <button onClick={() => void result.refetch()}>读取失败，重新读取</button> :
        result.isFetching || !result.data ? <p>正在读取终稿…</p> :
        <>
          {article ? <div className="wk-final-text wk-article" tabIndex={0} dangerouslySetInnerHTML={{ __html: html }} />
            : <div className="wk-final-text" tabIndex={0}>{result.data.text}</div>}
          <div>
            <span role="status">{notice}</span>
            <button disabled={busy} onClick={copy}><Copy />复制{kind === 'article' ? '全文' : '中文字幕'}</button>
            {article && !notice && <small>复制保留图文排版，纯文本粘贴为 Markdown</small>}
          </div>
        </>
      )}
    </div>
  );
}
