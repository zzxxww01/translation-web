import type { ReactNode } from 'react';
import { ArrowRight, ArrowUpRight, Check, Copy, Download } from 'lucide-react';
import { DeskLink } from '@/components/layout/DeskLinks';
import { displayTime, type Step } from './api';
import { archiveDate, labels, platforms, type Row } from './deliveryRows';
import { useDelivery } from './useDelivery';

export function Jump({ url, children }: { url?: string; children: ReactNode }) {
  if (!url) return null;
  if (/^\/(?!\/)/.test(url)) return <DeskLink to={url}>{children}<ArrowUpRight /></DeskLink>;
  if (/^https?:\/\//i.test(url)) return <a href={url} target="_blank" rel="noreferrer">{children}<ArrowUpRight /></a>;
  return null;
}

export function Heading({ row, label, title, children }: { row: Row; label?: string; title?: string; children?: ReactNode }) {
  return <>
    <div className="dl-meta">
      <b data-tone={row.report?.missing.length ? 'wait' : 'ok'}>{label || row.tag}</b>
      {row.source && <span>{row.source}</span>}
      {row.date > 0 && <span>{row.report ? row.report.due + ' 交付'
        : row.history ? archiveDate(row.date) : displayTime(row.date)}</span>}
      {row.direct && <strong>@我</strong>}
      {children}
    </div>
    <h2>{title || row.title}</h2>
  </>;
}

export function Guide({ warning, children }: { warning?: boolean; children: ReactNode }) {
  return <div className="dl-guide" data-warning={warning || undefined}>{children}</div>;
}

export function Status({ row }: { row: Row }) {
  const { run, record, busy } = useDelivery();
  const done = !!row.usage.published;
  const later = !!row.usage.later;
  const scope = row.platform === 'slack' ? '本条' : platforms[row.platform];
  if (row.post?.state === 'ignored' || row.supplement || row.report || row.note?.state === 'done' ||
    row.note?.archiveKind === 'restored') return null;
  const action = row.platform === 'slack' ? '已处理' : '已发布';
  const toggle = (step: Step, wasMarked: boolean) => run(async () => {
    await record(row, step, wasMarked ? '' : row.post?.version || row.note?.version || '1');
  });
  return <div className="dl-secondary">
    {!later && <button disabled={busy} onClick={() => toggle('published', done)}
      title={'仅记录' + scope + '的处理状态，不会发送任何内容'}>{done ? '撤销标记' : '标记' + action}</button>}
    {!done && <button disabled={busy} onClick={() => toggle('later', later)}>
      {later ? '放回待办' : row.platform === 'slack' ? '稍后跟进' : '暂不发'}</button>}
    <span>{done ? scope + ' · 本人确认' + action : later ? '已收起，可在历史中找回' : '只记录进度，不会发送'}</span>
  </div>;
}

export interface ButtonStep {
  key: Step;
  text: string;
  onClick: () => void;
  disabled?: boolean;
  download?: boolean;
}

export function Steps({ row, actions, hint, children }: {
  row: Row; actions: ButtonStep[]; hint?: string; children?: ReactNode;
}) {
  const { busy, next } = useDelivery();
  const done = (s: ButtonStep) => !!row.steps[s.key] && row.steps[s.key] === row.usage[s.key]?.stamp;
  const first = actions.find(s => !done(s) && !s.disabled);
  const completed = actions.filter(done).length;
  const text = row.changed.length ? row.changed.map(k => labels[k]).join('、') + '已更新，请重新取用'
    : completed && completed === actions.length && row.meta?.pack?.sets && row.meta.pack.sets.length > 1
      ? (row.meta.pack.kind === 'pictures' ? '已下载配图' : '已下载字幕') + '，配文可逐条复制'
    : completed && completed === actions.length ? '已全部取用，可再次复制'
    : completed ? '已取 ' + completed + ' / ' + actions.length + ' 项，稍后可继续' : hint;
  return <footer className="dl-steps">
    <div className="dl-meter" role="status">
      {actions.length > 1 && <span>{actions.map(a => <i key={a.key} data-done={done(a)} />)}</span>}
      {text}
    </div>
    <div className="dl-actions">
      {children}
      {actions.map(a => <button key={a.key} className="dl-btn"
        data-style={done(a) ? 'done' : first === a ? 'primary' : undefined}
        disabled={busy || a.disabled} onClick={a.onClick}>
        {done(a) ? <Check /> : a.download ? <Download /> : <Copy />}{a.text}
      </button>)}
      {next && <button className="dl-btn dl-next" data-style={!first && completed > 0 ? 'primary' : undefined}
        disabled={busy} onClick={next}>下一项<ArrowRight /></button>}
    </div>
  </footer>;
}
