import { lazy, Suspense, useState, type ReactNode } from 'react';
import { toast } from 'sonner';
import { DeskLink } from '@/components/layout/DeskLinks';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight, Check, ChevronDown, ChevronRight, CircleCheck, FileText, Inbox, Mail, MessagesSquare,
  Newspaper, NotebookTabs, Radio, CalendarDays, type LucideIcon,
} from 'lucide-react';
import { Prepared } from './Prepared';
import { preparing, boardKey, displayTime, markFollowup, type Followup, type ReviewBoard, type ReviewSummary } from './api';
import { groupOf, hasCaption, kindOf, kindOrder, taskType, workNames, type WorkFilter } from './taskGroups';
import { outputPanel, useDeskPanel, usePanelPosition } from './deskRoute';
import { ReplyDraft } from './ReplyDraft';
import { CopyDestination } from './CopyDestination';
import './workTypes.css';

const Articles = lazy(() => import('@/features/slack/inbox/ArticleImportButtons').then(m => ({ default: m.ArticleImportButtons })));
const Media = lazy(() => import('@/features/slack/inbox/MediaButtons').then(m => ({ default: m.MediaButtons })));

const icons = { dm: Mail, channel: MessagesSquare, post: FileText, article: Newspaper, media: Radio,
  report: CalendarDays, other: NotebookTabs };
const destinations = {
  dm: ['/slack', '浏览 Slack', '核对私信和草稿，复制后回原私信粘贴。'],
  channel: ['/slack', '浏览 Slack', '查看上下文，复制回复后回原讨论粘贴。'],
  post: ['/post', '手动翻译', '点标题审全文和配图，需要改稿时点「精修」。'],
  article: ['/articles', '文章库', '审核公众号图文后复制。要修改译稿，点「对照编辑」。'],
  media: ['/media', '音视频项目', '分别审核配文和字幕，可直接下载成片或字幕文件。'],
  report: ['/workbench?report=monthly', '打开月报', '核对平台数据，复制英文月报。'],
  other: ['/tools', '工具箱', '查看原始要求，完成后收起。'],
};

export function FollowupRow({ item, compact, copied }: {
  item: Followup; compact?: boolean; copied?: () => void;
}) {
  const client = useQueryClient();
  const { material } = item;
  const active = preparing(item);
  const reply = !active && item.state !== 'done' && (!!item.draft || item.kind === 'dm' || item.kind === 'channel');
  const first = item.state === 'open' && item.production?.find(p => p.state === 'ready' && p.kind !== 'reply');
  const { expanded: show, toggle } = useDeskPanel(!reply && first
    ? outputPanel(item.id, item.version, first) : 'reply:' + item.id + ':' + item.version);
  const row = usePanelPosition<HTMLLIElement>(show && reply);
  const slack = item.url.startsWith('/slack?') && item.url +
    (item.messageTs ? '&at=' + encodeURIComponent(item.messageTs) : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function mark(target: Followup) {
    const updated = await markFollowup(target);
    await client.cancelQueries({ queryKey: boardKey });
    client.setQueryData<ReviewBoard>(boardKey, board => board && ({
      ...board, followups: board.followups?.map(row =>
        row.id === updated.id && row.version === target.version ? updated : row),
    }));
    if (updated.state !== 'done') void client.invalidateQueries({ queryKey: boardKey });
    return updated;
  }
  async function handle() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const updated = await mark(item);
      if (updated.state === 'done') toast.success('已移至已处理的跟进', {
        duration: 6500,
        action: { label: '撤销', onClick: () => {
          void mark(updated).catch(() => {
            toast.error('跟进状态已变化，正在重新读取');
            void client.invalidateQueries({ queryKey: boardKey });
          });
        } },
      });
    } catch {
      setError('未能更新，正在重新读取跟进状态。');
      void client.invalidateQueries({ queryKey: boardKey });
    } finally {
      setBusy(false);
    }
  }

  return (
    <li ref={row} className="wk-follow" data-state={item.state} data-follow={item.id} data-compact={!!compact}>
      <div className="wk-info">
        {!compact && <div className="wk-person">
          <b>{item.author}</b>
          <time>{displayTime(item.postedAt)}</time>
          {item.kind === 'channel' && <small title={item.conversation}>#{item.conversation}</small>}
        </div>}
        <div className="wk-detail">
          {compact ? <strong>{item.production?.[0]?.kind === 'transcript' ? '音频双语稿' : '视频字幕'}</strong> :
            reply || first ? <button className="wk-subject" aria-expanded={show} onClick={toggle}>
              <strong>{item.title}</strong>
            </button> : slack ? <DeskLink to={slack} className="wk-subject"><strong>{item.title}</strong></DeskLink>
              : <strong>{item.title}</strong>}
          {item.state === 'waiting' && <em>等素材</em>}
          {item.direct && <em>@我</em>}
          {item.state === 'done' && <em>{item.resolvedBy === 'reply' ? '已在 Slack 回复' :
            item.resolvedBy === 'withdrawn' ? '对方已撤回' : '已手动处理'}</em>}
          {active && <em>自动处理中</em>}
          {material && item.state === 'open' && !item.production && <em>素材已到</em>}
          {!compact && <p>{item.note}</p>}
        </div>
        <div className="wk-actions">
          {copied && <button className="wk-draft" onClick={copied}>查看已复制配文 <ChevronRight /></button>}
          {reply && (
            <button className="wk-draft" aria-expanded={show} onClick={toggle}>
              {show ? '收起草稿' : item.state === 'waiting' ? '索取素材' : item.draft ? '查看草稿' : '写回复'} <ChevronDown />
            </button>
          )}
          {item.id.startsWith('sa-') && item.url.startsWith('https://') &&
            <a href={item.url} target="_blank" rel="noopener noreferrer">英文原文 <ArrowUpRight /></a>}
          {slack && (
            <DeskLink to={slack} title={item.conversation}>
              {item.kind === 'dm' ? '原私信' : '原讨论'} <ChevronRight />
            </DeskLink>
          )}
          {!active && <button className="wk-mark" disabled={busy} onClick={handle}>
            {item.state === 'done' ? '恢复待办' : <><Check />{compact ? item.production?.[0]?.kind === 'transcript' ?
              '双语稿已处理' : '字幕已处理' : '标为已处理'}</>}
          </button>}
        </div>
      </div>
      {item.state === 'open' && item.production?.map(output =>
        <Prepared key={output.key} id={item.id} version={item.version} output={output} />)}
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
  copied: ReviewSummary[];
  recent?: ReviewSummary;
  reviewCopy: (task: ReviewSummary) => void;
  followups: Followup[];
  monthly?: ReviewBoard['monthly'];
  monthLink: ReactNode;
  value: WorkFilter;
  change: (value: WorkFilter) => void;
  start: (tasks: ReviewSummary[]) => void;
  renderTask: (task: ReviewSummary) => ReactNode;
  records: ReactNode;
};
export function WorkTypes({ tasks, copied, recent, reviewCopy, followups, monthly, monthLink, value, change, start, renderTask, records }: Props) {
  const visible = followups.filter(r => r.state !== 'done');
  const done = followups.filter(r => r.state === 'done');
  const sections = kindOrder.map(id => {
    const name = workNames[id], Icon = icons[id];
    const rows = tasks.filter(r => kindOf(r) === id);
    const ready = rows.filter(r => groupOf(r) === 'ready' && taskType(r) !== '内部提醒');
    const notes = visible.filter(r => r.kind === id && !hasCaption(r, rows));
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
    id === 'report' && monthly ? (
      <DeskLink key={id} to="/workbench?report=monthly" data-kind="report" className="wk-month">
        <Icon aria-hidden /><span>{name}</span><b>{monthly.missing.length && monthly.status !== 'sent' ?
          '缺 ' + monthly.missing.length + ' 项' : hint || (monthly.status === 'ready' ? '待审核' : '待补数')}</b>
        <ChevronRight aria-hidden />
      </DeskLink>
    ) : <button key={id} aria-pressed={value === id} onClick={() => change(id)} data-kind={id}>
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
        <div className="wk-divider" aria-hidden>进度与记录</div>
        {records}
        {(done.length > 0 || value === 'handled') && menu('handled', '已处理的跟进', CircleCheck, done.length)}
      </nav>
      <div className="wk-content">
        {recent && (value === 'any' || value === kindOf(recent)) && (
          <div className="wk-recent">
            <CircleCheck aria-hidden /><span>已复制</span><b>{recent.title}</b>
            <button onClick={() => reviewCopy(recent)}>查看刚复制的稿件和素材<ChevronRight /></button>
            <CopyDestination platform={recent.platform} />
          </div>
        )}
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
                {value === 'any' ? <h2>
                  <button className="wk-group-link" onClick={() => change(id)}>
                    {name} <span>{amount || ''}</span><ChevronRight aria-hidden />
                  </button>
                </h2> : <>
                  <p className="wk-guide">{destinations[id][2]}</p>
                  <DeskLink className="wk-library" to={destinations[id][0]}>
                    {destinations[id][1]}<ChevronRight aria-hidden />
                  </DeskLink>
                </>}
                {value === 'any' && ready.length > 0 && <button onClick={() => start(ready)}>
                  {ready.length > 1 ? '连续审核 ' + ready.length + ' 份译稿' : '审核译稿'} <ArrowUpRight />
                </button>}
              </div>
              {empty && <p className="wk-empty">暂无{name}任务</p>}
              {report && monthLink}
              {!empty && !report && (
                <ul>
                  {notes.filter(r => r.state === 'open').map(item => {
                    const text = item.kind === 'media' && copied.find(t => item.reviewId === t.id && kindOf(t) === 'media');
                    return <FollowupRow item={item} key={item.id} copied={text ? () => reviewCopy(text) : undefined} />;
                  })}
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
