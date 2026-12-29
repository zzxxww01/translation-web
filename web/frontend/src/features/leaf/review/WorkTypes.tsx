import { lazy, Suspense, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight, Check, ChevronDown, CircleCheck, FileText, Inbox, Mail, MessagesSquare,
  Newspaper, NotebookTabs, Radio, CalendarDays, type LucideIcon,
} from 'lucide-react';
import { Prepared } from './Prepared';
import { preparing, boardKey, displayTime, markFollowup, type Followup, type ReviewBoard, type ReviewSummary } from './api';
import { groupOf, kindOf, type WorkFilter } from './taskGroups';
import { ReplyDraft } from './ReplyDraft';
import './workTypes.css';

const Articles = lazy(() => import('@/features/slack/inbox/ArticleImportButtons').then(m => ({ default: m.ArticleImportButtons })));
const Media = lazy(() => import('@/features/slack/inbox/MediaButtons').then(m => ({ default: m.MediaButtons })));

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
  const { material } = item;
  const active = preparing(item);
  const reply = !active && item.state !== 'done' && (item.draft || item.kind === 'dm' || item.kind === 'channel');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function handle() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const updated = await markFollowup(item);
      await client.cancelQueries({ queryKey: boardKey });
      client.setQueryData<ReviewBoard>(boardKey, board => board && ({
        ...board, followups: board.followups?.map(row =>
          row.id === updated.id && row.version === item.version ? updated : row),
      }));
    } catch {
      setError('未能更新，正在重新读取跟进状态。');
      void client.invalidateQueries({ queryKey: boardKey });
    } finally {
      setBusy(false);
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
          {item.state === 'done' && <em>{item.resolvedBy === 'reply' ? '已在 Slack 回复' :
            item.resolvedBy === 'withdrawn' ? '对方已撤回' : '已手动处理'}</em>}
          {active && <em>自动处理中</em>}
          {material && item.state === 'open' && !item.production && <em>素材已到</em>}
          <p>{item.note}</p>
        </div>
        <div className="wk-actions">
          {reply && (
            <button className="wk-draft" aria-expanded={show} onClick={() => toggle(!show)}>
              {show ? '收起草稿' : item.draft ? '查看草稿' : '写回复'} <ChevronDown />
            </button>
          )}
          {item.id.startsWith('sa-') && item.url.startsWith('https://') &&
            <a href={item.url} target="_blank" rel="noopener noreferrer">英文原文 <ArrowUpRight /></a>}
          {item.url.startsWith('/slack?') && (
            <Link to={item.url} target="_blank" rel="noopener noreferrer" title={item.conversation}>
              {item.kind === 'dm' ? '原私信' : '原讨论'} <ArrowUpRight />
            </Link>
          )}
          {!active && <button className="wk-mark" disabled={busy} onClick={handle}>
            {item.state === 'done' ? '恢复待办' : <><Check /> 标为已处理</>}
          </button>}
        </div>
      </div>
      {item.state === 'open' && item.production?.map(output =>
        <Prepared key={output.key} id={item.id} output={output} />)}
      {error && <span role="alert">{error}</span>}
      {show && reply && <ReplyDraft key={item.version} item={item} />}
      {material && item.state === 'open' && (!item.production || item.production.some(p => p.state === 'failed')) && (
        <div className="wk-material">
          <Suspense fallback={<span>正在读取素材…</span>}>
            {!!material.articles?.length && <Articles size="sm" links={material.articles} source={{
              channel_id: material.channel_id, thread_ts: material.thread_ts, channel_name: item.conversation,
            }} />}
            {!!material.media?.length && <Media size="sm" links={material.media}
              channelId={material.channel_id} threadTs={material.thread_ts} />}
          </Suspense>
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
  records: ReactNode;
};
export function WorkTypes({ tasks, followups, monthly, monthLink, value, change, start, renderTask, records }: Props) {
  const visible = followups.filter(r => r.state !== 'done');
  const done = followups.filter(r => r.state === 'done');
  const sections = kinds.map(([id, name, Icon]) => {
    const rows = tasks.filter(r => kindOf(r) === id);
    const ready = rows.filter(r => groupOf(r) === 'ready');
    const notes = visible.filter(r => r.kind === id);
    const report = id === 'report' ? monthly : null;
    const amount = rows.length + notes.filter(r => r.state === 'open' && !preparing(r)).length +
      Number(report?.status === 'due' || report?.status === 'ready');
    const waiting = notes.filter(r => r.state === 'waiting').length;
    const processing = notes.filter(preparing).length;
    const hint = report?.status === 'preparing' ? '汇总中' : report?.status === 'sent' ? '已提交' :
      [processing ? '处理中 ' + processing : '', waiting ? '等素材 ' + waiting : ''].filter(Boolean).join(' · ');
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
        {records}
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
