import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  ArrowUpRight,
  AudioLines,
  CalendarDays,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Clapperboard,
  FileText,
  Inbox,
  ListFilter,
  MessageSquareText,
  Plus,
  Search,
  Slack,
  Sparkles,
  X,
} from 'lucide-react';
import type { Project as Article } from '@/shared/types';
import { draftsApi } from '../post/drafts';
import { useRuns } from '../skills/hooks';
import { apiClient } from '@/shared/api/client';
import {
  tasks,
  sources,
  activeRun,
  isMedia,
  runLabel,
  skillTitle,
  runTitle,
  type Incoming,
  type Task,
} from './queue';
import type { Board } from './api';
import { Delivery, DeliveryHistory } from './Delivery';
import { filters } from './workflow';
import { Intake } from './Intake';
import { StudioArt } from './StudioArt';
import './desk.css';

const icons = { 帖子: MessageSquareText, 文章: FileText, 音视频: Clapperboard, Agent: Sparkles };
const date = new Intl.DateTimeFormat('zh-CN', {
  month: 'long',
  day: 'numeric',
  weekday: 'short',
  timeZone: 'Asia/Shanghai',
});
const stamp = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  timeZone: 'Asia/Shanghai',
});
const clock = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'Asia/Shanghai',
});
const localDay = (ms: number) => Math.floor((ms + 8 * 3600000) / 86400000);
function updated(at: number, now: number) {
  if (!at) return '';
  const ms = at * 1000;
  const days = localDay(now) - localDay(ms);
  return days === 0 ? clock.format(ms) : days === 1 ? '昨天' : stamp.format(ms);
}

export function SourcesMenu() {
  const [open, show] = useState(false);
  return (
    <div
      className="source-options"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) show(false);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') show(false);
      }}
    >
      <button className="plain-action" aria-expanded={open} onClick={() => show(!open)}>
        其他来源 <ChevronDown size={14} />
      </button>
      {open && (
        <div className="source-list">
          {['本地导入', 'Google Drive', 'OneDrive / SharePoint', 'RSS'].map((n) => (
            <div key={n}>
              {n}
              <small>待接入</small>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function Desk({
  board,
  media,
  busy,
  loading,
  failed,
  collect,
}: {
  board?: Board;
  media: boolean;
  busy: boolean;
  loading: boolean;
  failed: boolean;
  collect: (c: string, t: string) => void;
}) {
  const [params, set] = useSearchParams();
  const [limit, more] = useState(14);
  const [search, find] = useState('');
  const drafts = useQuery({
    queryKey: ['post-drafts', 'desk'],
    queryFn: () => draftsApi.list('', '', 'no'),
    enabled: !media,
    staleTime: 30000,
    refetchInterval: 60000,
  });
  const articles = useQuery({
    queryKey: ['articles', 'projects', 'delivery'],
    queryFn: () => apiClient.get<Article[]>('/projects?with_delivery=true'),
    enabled: !media,
    staleTime: 15000,
    refetchInterval: 30000,
  });
  const agents = useRuns(true);
  const activity = useQuery({
    queryKey: ['leaf-incoming'],
    queryFn: () => apiClient.get<{ items: Incoming[] }>('/leaf/incoming'),
    staleTime: 45000,
    refetchInterval: 120000,
    retry: false,
  });
  const jobs = agents.data ?? [];
  const queue = tasks(
    board,
    media ? [] : (drafts.data?.items ?? []),
    media ? [] : (articles.data ?? []),
    jobs,
  );
  const incoming = sources(activity.data?.items ?? [], board);
  const projects = queue.filter((t) => t.kind === '音视频');
  const rows = media ? [...projects, ...incoming] : [...queue, ...incoming];
  const tabs = media ? ['全部', '项目', '视频', '音频'] : ['全部', '帖子', '文章', '音视频', 'Agent'];
  const tab = tabs.includes(params.get('tab') || '') ? params.get('tab')! : '全部';
  const stages = Array.from(new Set([...filters, ...rows.flatMap((t) => [t.stage, ...(t.steps || [])])]));
  const hasStage = (t: Task, key: string) => !key || t.stage === key || t.steps?.some((s) => s === key);
  const stage = params.get('stage') || '';
  const matches = (t: Task, key: string) =>
    key === '全部' || (media ? (key === '项目' ? !!t.project : t.group === key) : t.kind === key);
  const candidates = rows.filter(
    (t) =>
      matches(t, tab) &&
      [t.title, t.info, t.kind, t.label].join(' ').toLowerCase().includes(search.trim().toLowerCase()),
  );
  const visible = candidates.filter((t) => hasStage(t, stage));
  const reset = () => {
    find('');
    set(media ? {} : { classic: '1' }, { replace: true });
  };
  const update = (key: string, value: string) => {
    more(14);
    const next = new URLSearchParams(params);
    if (!media) next.set('classic', '1');
    if (key === 'tab') next.delete('stage');
    if (value && (key !== 'tab' || value !== '全部')) next.set(key, value);
    else next.delete(key);
    set(next, { replace: true });
  };
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => tick(Date.now()), 60000);
    return () => window.clearInterval(timer);
  }, []);
  const runs = jobs
    .filter((r) => (media ? isMedia(r) : activeRun(r)))
    .sort((a, b) => Number(activeRun(b)) - Number(activeRun(a)) || b.updated_at - a.updated_at);
  const attention = rows.filter((r) => r.stage === '需留意').length;
  const missing = [
    failed && '项目',
    agents.isError && 'Agent',
    activity.isError && 'Slack',
    !media && drafts.isError && '帖子',
    !media && articles.isError && '文章',
  ].filter(Boolean);
  const pending = loading || activity.isLoading || (!media && (drafts.isLoading || articles.isLoading));
  return (
    <div className="desk">
      <header className="desk-head">
        <div className="desk-title">
          <h1>{media ? '音视频' : '内容工作台'}</h1>
          <span>
            <CalendarDays size={15} />
            {date.format(now)}
          </span>
        </div>
        <div className="desk-actions">
          {!media && <Link to="/workbench">译文审核</Link>}
          <SourcesMenu />
          <button className="desk-primary" onClick={() => set({ pick: '1' })}>
            <Slack size={17} />从 Slack 选取
          </button>
        </div>
      </header>
      {missing.length > 0 && (
        <div className="desk-warning" role="status">
          {missing.join('、')} 数据暂时不可用，其他内容仍可操作。
        </div>
      )}
      <div className="desk-grid">
        <div className="desk-main">
          {!media && (
            <Intake
              board={board}
              filter={(s) => {
                find('');
                more(14);
                set({ stage: s }, { replace: true });
                document.querySelector('.desk-queue')?.scrollIntoView();
              }}
            />
          )}
          <section className="desk-queue">
            <div className="desk-line">
              <h2>
                {media ? '节目与素材' : '内容清单'}
                <span className="desk-total">{rows.length}</span>
              </h2>
              <div className="desk-tools">
                <label className="desk-search">
                  <Search size={16} />
                  <input
                    autoComplete="off"
                    aria-label="搜索工作台"
                    placeholder={media ? '搜索节目或文件' : '搜索标题或来源'}
                    value={search}
                    onChange={(e) => find(e.target.value)}
                  />
                  {search && (
                    <button aria-label="清空搜索" onClick={() => find('')}>
                      <X size={14} />
                    </button>
                  )}
                </label>
                <label className="desk-filter" data-on={!!stage}>
                  <ListFilter size={16} />
                  <span>{stage || '状态'}</span>
                  <ChevronDown size={13} />
                  <select
                    aria-label="按状态筛选"
                    value={stage}
                    onChange={(e) => update('stage', e.target.value)}
                  >
                    <option value="">所有状态</option>
                    {Array.from(new Set([...stages, ...(stage ? [stage] : [])])).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
              </div>
            </div>
            <div className="desk-tabs" role="group" aria-label="内容类型">
              {tabs.map((t) => (
                <button key={t} onClick={() => update('tab', t)} aria-pressed={tab === t}>
                  {t}
                  <small>{rows.filter((row) => matches(row, t)).length}</small>
                </button>
              ))}
            </div>
            <div className="desk-flow" role="group" aria-label="进度与交付">
              {filters.map((k) => (
                <button
                  key={k}
                  aria-pressed={stage === k}
                  onClick={() => update('stage', stage === k ? '' : k)}
                >
                  {k}
                  <strong>{candidates.filter((t) => hasStage(t, k)).length}</strong>
                </button>
              ))}
            </div>
            {media && (
              <p className="desk-hint">
                取自 Slack 频道最近同步的原帖和回复。选取后可新建项目或关联已有节目。
              </p>
            )}
            {visible.slice(0, limit).map((t) => {
              const Icon = t.group === '音频' ? AudioLines : icons[t.kind];
              return (
                <div className="desk-row" key={t.key}>
                  <Link className="row-target" to={t.to} title={t.title}>
                    <span className="desk-icon" data-kind={t.kind}>
                      <Icon size={19} />
                    </span>
                    <span className="desk-name">
                      <strong>{t.title}</strong>
                      <span>
                        {t.kind} <i /> {t.info}
                      </span>
                    </span>
                    <span className="desk-state" data-stage={t.stage}>
                      {t.label}
                    </span>
                    <time title={t.at ? new Date(t.at * 1000).toLocaleString('zh-CN') : ''}>
                      {updated(t.at, now)}
                    </time>
                    <ChevronRight size={15} className="row-arrow" />
                  </Link>
                  {t.subject && (
                    <Delivery compact entries={board?.deliveries} subject={t.subject} title={t.title} />
                  )}
                  {t.collect && (
                    <button
                      className="add-topic"
                      disabled={busy}
                      title="加入项目并查看原帖讨论"
                      aria-label={'加入工作台 · ' + t.title}
                      onClick={() => collect(...t.collect!)}
                    >
                      <Plus size={16} />
                    </button>
                  )}
                </div>
              );
            })}
            {visible.length > limit && (
              <button className="more-tasks" onClick={() => more((n) => n + 20)}>
                显示更多 · 还剩 {visible.length - limit} 项 <ChevronDown size={14} />
              </button>
            )}
            {!visible.length && (
              <div className="desk-empty">
                <Inbox size={30} />
                <h3>{pending ? '正在读取清单…' : '没有符合条件的内容'}</h3>
                {!pending &&
                  (search || stage || tab !== '全部' ? (
                    <button onClick={reset}>清除筛选</button>
                  ) : (
                    <Link to="/slack">前往 Slack 浏览原帖 →</Link>
                  ))}
              </div>
            )}
          </section>
        </div>
        <aside className="desk-rail">
          <section className="studio">
            <StudioArt />
            <div className="studio-copy">
              <h2>{media ? '制作新一期' : '音视频制作'}</h2>
              <p>
                {media
                  ? '选取 Slack 中的音频或视频，关联已有节目或另建项目。'
                  : '校对一份双语稿，制作字幕视频、中文播客和短片。'}
              </p>
              <Link to={media ? '/media?pick=1' : '/media'}>
                {media ? '选取节目素材' : '进入音视频'}
                <ArrowRight size={16} />
              </Link>
            </div>
          </section>
          {!media && incoming.length > 0 && (
            <section className="desk-block">
              <div className="desk-line">
                <h3>Slack 音视频</h3>
                <Link to="/media">
                  查看全部 <ChevronRight size={14} />
                </Link>
              </div>
              {incoming.slice(0, 3).map((t) => (
                <Link className="rail-item" key={t.key} to={t.to} title={t.title}>
                  {t.group === '音频' ? <AudioLines size={17} /> : <Clapperboard size={17} />}
                  <span>{t.title}</span>
                  <ArrowUpRight size={14} />
                </Link>
              ))}
            </section>
          )}
          <section className="desk-block">
            <div className="desk-line">
              <h3>{media ? '字幕与播客会话' : 'Agent 动态'}</h3>
              <Link to="/skills?new=1">
                新对话 <Plus size={14} />
              </Link>
            </div>
            {runs.slice(0, 4).map((r) => (
              <Link className="rail-item" to={'/skills?run=' + r.id} key={r.id} title={runTitle(r)}>
                <i className="run-dot" data-state={runLabel(r)} />
                <span>
                  {skillTitle(r.skill)} · {runTitle(r)}
                </span>
                <small>{runLabel(r)}</small>
              </Link>
            ))}
            {!runs.length && (
              <p className="desk-hint">
                {agents.isLoading
                  ? '读取会话中…'
                  : agents.isError
                    ? '暂时无法读取会话'
                    : media
                      ? '暂无相关会话'
                      : '暂无进行中或待处理的会话'}
              </p>
            )}
          </section>
          {!!attention && (
            <button
              className="attention-link"
              onClick={() => {
                find('');
                set({ stage: '需留意' }, { replace: true });
                document.querySelector('.desk')?.scrollIntoView();
              }}
            >
              <CircleAlert size={16} />
              {attention} 项需要留意 <ArrowRight size={15} />
            </button>
          )}
          <DeliveryHistory entries={board?.deliveries} media={media} />
          <Link className="history-link" to="/post">
            历史待核实 · 翻译记录 <ArrowUpRight size={14} />
          </Link>
        </aside>
      </div>
    </div>
  );
}
