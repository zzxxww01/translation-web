import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight, Check, ChevronDown, CircleCheck, ClipboardCopy, FileText, Inbox, Mail, MessagesSquare,
  Newspaper, NotebookTabs, Radio, CalendarDays, type LucideIcon,
} from 'lucide-react';
import { boardKey, displayTime, markFollowup, type Followup, type ReviewBoard, type ReviewSummary } from './api';
import { groupOf, kindOf, type WorkFilter } from './taskGroups';
import './workTypes.css';

const kinds = [
  ['dm', '私信回复', Mail],
  ['channel', '频道回复', MessagesSquare],
  ['post', '帖子翻译', FileText],
  ['article', '长文翻译', Newspaper],
  ['media', '音视频', Radio],
  ['report', '月报', CalendarDays],
  ['other', '其他跟进', NotebookTabs],
] as const;

export function FollowupRow({ item }: { item: Followup }) {
  const client = useQueryClient();
  const [show, toggle] = useState(false);
  const [copy, setCopy] = useState<'idle' | 'ok' | 'manual'>('idle');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function handle() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const updated = await markFollowup(item);
      client.setQueryData<ReviewBoard>(boardKey, board => board && ({
        ...board, followups: board.followups?.map(row =>
          row.id === updated.id && row.version === item.version ? updated : row),
      }));
    } catch {
      setError('未能更新，请刷新后重试。');
    } finally {
      setBusy(false);
    }
  }
  async function copyReply() {
    try {
      await navigator.clipboard.writeText(item.draft);
      setCopy('ok');
    } catch {
      setCopy('manual');
    }
  }
  return (
    <li className="wk-follow" data-state={item.state}>
      <div className="wk-info">
        <div className="wk-person">
          <b>{item.author}</b>
          <time>{displayTime(item.postedAt)}</time>
          {item.kind === 'channel' && <small title={item.conversation}>#{item.conversation}</small>}
        </div>
        <div className="wk-detail">
          <strong>{item.title}</strong>
          {item.state === 'waiting' && <em>等素材</em>}
          {item.direct && <em>@我</em>}
          <p>{item.note}</p>
        </div>
        <div className="wk-actions">
          {item.draft && (
            <button className="wk-draft" aria-expanded={show} onClick={() => toggle(!show)}>
              {show ? '收起草稿' : '查看草稿'} <ChevronDown />
            </button>
          )}
          {item.url.startsWith('/slack?') && (
            <Link to={item.url} target="_blank" rel="noopener noreferrer" title={item.conversation}>
              {item.kind === 'dm' ? '原私信' : '原讨论'} <ArrowUpRight />
            </Link>
          )}
          <button className="wk-mark" disabled={busy} onClick={handle}>
            {item.state === 'done' ? '恢复待办' : <><Check /> 标为已处理</>}
          </button>
        </div>
      </div>
      {error && <span role="alert">{error}</span>}
      {show && item.draft && (
        <div className="wk-reply">
          <p>{item.draft}</p>
          <div>
            <span role="status">
              {copy === 'manual' ? '浏览器未允许复制，请选中文字手动复制' : copy === 'ok'
                ? '已复制，尚未发送' : '回复草稿 · 仅复制，由你发送'}
            </span>
            <button onClick={copyReply}><ClipboardCopy />复制回复</button>
          </div>
        </div>
      )}
    </li>
  );
}

type Props = {
  tasks: ReviewSummary[];
  followups: Followup[];
  monthly?: ReviewBoard['monthly'];
  monthLink: ReactNode;
  value: WorkFilter;
  change: (value: WorkFilter) => void;
  start: (tasks: ReviewSummary[]) => void;
  renderTask: (task: ReviewSummary) => ReactNode;
};
export function WorkTypes({ tasks, followups, monthly, monthLink, value, change, start, renderTask }: Props) {
  const visible = followups.filter(r => r.state !== 'done');
  const done = followups.filter(r => r.state === 'done');
  const sections = kinds.map(([id, name, Icon]) => {
    const rows = tasks.filter(r => kindOf(r) === id);
    const ready = rows.filter(r => groupOf(r) === 'ready');
    const notes = visible.filter(r => r.kind === id);
    const report = id === 'report' ? monthly : null;
    const amount = rows.length + notes.filter(r => r.state === 'open').length +
      Number(report?.status === 'due' || report?.status === 'ready');
    const waiting = notes.filter(r => r.state === 'waiting').length;
    const hint = report?.status === 'preparing' ? '汇总中' : report?.status === 'sent' ? '已提交' :
      waiting ? (amount ? '另有 ' + waiting + ' 项等素材' : '等素材 ' + waiting) : '';
    return { id, name, Icon, rows, ready, notes, amount, hint, report };
  });
  const total = sections.reduce((n, s) => n + s.amount, 0);
  const menu = (id: WorkFilter, name: string, Icon: LucideIcon, count: number, hint?: string) => (
    <button key={id} aria-pressed={value === id} onClick={() => change(id)} data-kind={id}>
      <Icon aria-hidden />
      <span>{name}{!!hint && count > 0 && <small>{hint}</small>}</span>
      <b>{count || hint || 0}</b>
    </button>
  );
  return (
    <div className="wk-layout">
      <nav className="wk-menu" aria-label="按工作类型筛选">
        {menu('any', '全部待办', Inbox, total)}
        {sections.map(s => menu(s.id, s.name, s.Icon, s.amount, s.hint))}
        {(done.length > 0 || value === 'handled') && menu('handled', '已处理的跟进', CircleCheck, done.length)}
      </nav>
      <div className="wk-content">
        {value === 'handled' && (
          <section className="wk-category">
            <h2>已处理的跟进 <span>{done.length}</span></h2>
            {done.length ? <ul>{done.map(item => <FollowupRow item={item} key={item.id} />)}</ul> :
              <p className="wk-empty">没有已处理的跟进</p>}
          </section>
        )}
        {sections.map(({ id, name, rows, ready, notes, amount, report }) => {
          const empty = !rows.length && !notes.length && !report;
          if (value === 'any' ? empty : value !== id) return null;
          return (
            <section className="wk-category" data-kind={id} key={id} aria-label={name}>
              <div className="wk-title">
                <h2>{name} <span>{amount || ''}</span></h2>
                {ready.length > 0 && <button onClick={() => start(ready)}>
                  {ready.length > 1 ? '连续审核 ' + ready.length + ' 份译稿' : '审核译稿'} <ArrowUpRight />
                </button>}
              </div>
              {empty && <p className="wk-empty">暂无{name}任务</p>}
              {report && monthLink}
              {!empty && !report && (
                <ul>
                  {notes.filter(r => r.state === 'open').map(item => <FollowupRow item={item} key={item.id} />)}
                  {rows.map(renderTask)}
                  {notes.filter(r => r.state === 'waiting').map(item => <FollowupRow item={item} key={item.id} />)}
                </ul>
              )}
            </section>
          );
        })}
        {value === 'any' && !tasks.length && !visible.length && !monthly && <p className="wk-empty">暂时没有待办</p>}
      </div>
    </div>
  );
}
