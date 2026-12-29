import { useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Archive,
  CalendarDays,
  Files,
  FileText,
  Image,
  MessagesSquare,
  Mail,
  Paperclip,
  Repeat2,
  Video,
  AudioLines,
  Newspaper,
  ArrowRight,
  AtSign,
  BookOpenCheck,
  CheckCheck,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CirclePause,
  FileDiff,
  Inbox,
  ListFilter,
  ScanSearch,
  Search,
  Sparkles,
  X,
  type LucideIcon,
} from 'lucide-react';
import {
  actionable,
  byType,
  reviewLanes,
  sourceName,
  workFor,
  kindOf,
  orderByKind,
  type WorkFilter,
  taskType,
  actionLabel,
  groupOf,
  groups,
  issues,
  matches,
  proofBrief,
  promptFor,
  titles,
  type Group,
} from './taskGroups';
import { preparing, displayTime, type Followup, type ReviewBoard, type ReviewSummary as Task } from './api';
import { WorkTypes, FollowupRow } from './WorkTypes';
import { QuickReview, type QuickActions } from './QuickReview';

const typeIcons: Record<string, LucideIcon> = {
  图文帖: Image, 文字帖: FileText, 长文翻译: Newspaper, 转发配文: Repeat2, 回复文案: MessagesSquare,
  视频配文: Video, 音频配文: AudioLines, 私信回复: Mail, 文章: Newspaper, 短讯: MessagesSquare,
};
export type ReviewBatch = { ids: Set<string>; type: string; finalsOnly?: boolean };

const icons: Record<Group, LucideIcon> = {
  ready: BookOpenCheck,
  compare: FileDiff,
  check: ScanSearch,
  retry: CircleAlert,
  working: Sparkles,
  paused: CirclePause,
  done: CheckCheck,
  ignored: Archive,
};
const cues: Record<Group, string> = {
  ready: '读一遍终稿，没问题就复制',
  compare: '在现有译文和新稿之间做选择',
  check: '选择你认可的方案，或告诉 AI 怎么改',
  retry: '进度已保留，可重试',
  working: '完成后自动更新，无需等待',
  paused: '先等原讨论有新进展',
  done: '可再次复制或重新审核',
  ignored: '已从待办移出',
};
type Props = {
  board: ReviewBoard;
  tasks: Task[];
  active: boolean;
  open: (item: Task, batch?: ReviewBatch) => void;
  scope: () => void;
  actions: QuickActions;
};
type Filter = Group | 'all' | 'mine' | 'history';

function RecordLinks({ count, select }: { count: (key: Group) => number; select: (key: Group) => void }) {
  return (['working', 'done', 'ignored'] as const).map(key => {
    const Icon = icons[key];
    const n = count(key);
    if (!n) return null;
    return (
      <button className="wk-record" key={key} onClick={() => select(key)}>
        <Icon aria-hidden /><span>{titles[key]}</span><b>{n}</b>
      </button>
    );
  });
}

function Row({ task: t, open, asset, quick }: {
  task: Task; open: (task: Task) => void; asset?: Followup;
  quick?: { actions: QuickActions; active: boolean; toggle: () => void };
}) {
  const [details, toggle] = useState(false);
  const expanded = quick ? quick.active : details;
  const row = useRef<HTMLLIElement>(null);
  useLayoutEffect(() => {
    if (!quick?.active || !row.current) return;
    const top = row.current.getBoundingClientRect().top;
    const list = row.current.closest('.ag-list')?.getBoundingClientRect();
    if (list && (top < list.top || top > list.top + list.height * 0.32)) {
      row.current.scrollIntoView?.({ block: 'start', behavior: 'instant' });
    }
  }, [quick?.active]);
  const group = groupOf(t);
  const work = workFor(t);
  const TypeIcon = typeIcons[taskType(t)] ?? FileText;
  const prompt = promptFor(t);
  const brief = group === 'ready' && !t.selection && proofBrief(t);
  const context = Array.from(
    new Set(
      t.proof
        ? [t.editor?.summary.trim(), t.proof.note, ...(t.proof.changes ?? []), ...(t.proof.options ?? [])]
        : [t.editor?.summary, ...(t.editor?.findings ?? []), ...(t.warnings ?? [])],
    ),
  ).filter((note) => note && note !== prompt);
  const when = t.state === 'done' ? t.copied_at : t.postedAt;
  return (
    <li ref={row} data-task={t.id} className="ag-task" data-expanded={expanded} data-group={group} data-quick={!!quick}>
      <div className="ag-entry">
        <button className="ag-open" onClick={() => quick ? quick.toggle() : open(t)}
          aria-expanded={quick ? expanded : undefined} disabled={quick?.actions.busy}>
          <span className="ag-job" data-family={work.family}>
            <span className="ag-symbol"><TypeIcon aria-hidden /></span>
            <span>
              <b>{group === 'ready' ? work.action : taskType(t)}</b>
              <span className="ag-meta">
                {t.platform && <span>{t.platform}</span>}
                {t.chars > 0 && <span>{t.chars} 字</span>}
                {t.manual && <span>保留手改</span>}
              </span>
            </span>
          </span>
          <span className="ag-what">
            <span className="ag-subject">
              <strong>{t.title || '待提取标题'}</strong>
              {t.direct && <b>@我</b>}
              {t.priorityLabel && actionable(t) && <b>{t.priorityLabel}</b>}
              {t.due && actionable(t) ? <b className="ag-due">排期 {displayTime(t.due)}</b> : null}
              {t.validUntil && actionable(t) && (
                <b className="ag-due" title="按北京时间，过期后自动收起，原稿仍可查阅">
                  建议最晚 {new Date(t.validUntil * 1000 - 1000).toLocaleDateString('zh-CN', {
                    timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric',
                  })}
                </b>
              )}
            </span>
            <span className="ag-prompt">
              {group === 'check' && (
                <span className="ag-issues">
                  {issues(t).map((tag) => <b key={tag}>{tag}</b>)}
                </span>
              )}
              <span className="ag-description">
                {brief && <strong className="ag-review-call">{brief.label}</strong>}
                {prompt}
              </span>
            </span>
          </span>
          <span className="ag-origin">
            <span className="ag-author" title={[t.who, sourceName(t)].filter(Boolean).join(' · ')}>
              {t.privateMessage ? sourceName(t) : t.who || sourceName(t)}
            </span>
            <time title={t.state === 'done' ? '复制时间' : t.postedAt ? '原帖时间' : '更新时间'}>
              {displayTime(when || t.updated)}
            </time>
          </span>
          <span className="ag-link">
            {quick ? <>{expanded ? '收起' : '看全文'}<ChevronDown /></> : <>{actionLabel(t)}<ArrowRight /></>}
          </span>
        </button>
        {quick ? (
          <button type="button" className="ag-more qv-open" onClick={() => open(t)} disabled={quick.actions.busy}
            aria-label={'精修 · ' + t.title} title="进入审稿页，查看原文、改稿和润色记录">
            精修
          </button>
        ) : <button
          className="ag-more"
          aria-expanded={expanded}
          title={expanded ? '收起详情' : '展开详情'}
          aria-label={(expanded ? '收起详情 · ' : '展开详情 · ') + t.title}
          onClick={() => toggle(!expanded)}
        >
          <ChevronDown />
        </button>}
      </div>
      {asset?.url.startsWith('/slack?') && (
        <div className="ag-attachment wk-asset">
          <AudioLines aria-hidden /> {asset.note}
          <Link to={asset.url} target="_blank" rel="noopener noreferrer">{asset.title}<ChevronRight /></Link>
        </div>
      )}
      {!!t.missingFiles && (
        <div className="ag-attachment">
          <Paperclip aria-hidden /> Slack 有 {t.missingFiles} 个附件不可用
          {t.slack_url?.startsWith('/slack?') && (
            <Link to={t.slack_url}>查看原讨论 <ChevronRight /></Link>
          )}
        </div>
      )}
      {quick?.active && <QuickReview task={t} actions={quick.actions} open={() => open(t)} />}
      {!quick && expanded && (
        <div className="ag-extra">
          <div>
            <b>任务来源</b>
            <span>
              {[t.who, sourceName(t), t.topic].filter(Boolean).join(' · ')} ·{' '}
              {displayTime(t.postedAt || t.updated)}
            </span>
          </div>
          {context.length > 0 && (
            <div>
              <b>补充说明</b>
              <ul>
                {context.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <b>下一步</b>
            <span>
              {group === 'ready' ? work.use : cues[group]}
              {t.slack_url?.startsWith('/slack?') && (
                <Link to={t.slack_url}>
                  查看 Slack 讨论 <ChevronRight />
                </Link>
              )}
            </span>
          </div>
        </div>
      )}
    </li>
  );
}

export function Agenda({ tasks, board, active, open, scope, actions }: Props) {
  const [preview, setPreview] = useState('');
  const [category, setCategory] = useState<Filter>('mine');
  const [kind, setKind] = useState<WorkFilter>('any');
  const [query, setQuery] = useState('');
  const filter = query.trim() ? 'all' : category;
  const [selectedType, setType] = useState('');
  const [direct, setDirect] = useState(false);
  const [issue, setIssue] = useState('');
  const [collapsed, collapse] = useState<Group[]>([]);
  const scroller = useRef<HTMLDivElement>(null);
  const position = useRef(0);
  const lastTask = useRef('');
  useLayoutEffect(() => {
    const list = scroller.current;
    if (!list || !active) return;
    list.scrollTop = position.current;
    if (lastTask.current)
      Array.from(list.querySelectorAll<HTMLElement>('[data-task]'))
        .find((e) => e.dataset.task === lastTask.current)
        ?.querySelector('button')
        ?.focus({ preventScroll: true });
  }, [active]);
  if (!active) return null;
  // Stage counts follow the chosen type. Type counts follow the current stage and search.
  const inType = (t: Task) => !selectedType || taskType(t) === selectedType || t.topic === selectedType;
  const inScope = tasks.filter(inType);
  const isHistory = (t: Task) => !!t.historyOnly && actionable(t);
  const mine = inScope.filter(t => actionable(t) && !t.historyOnly);
  const history = tasks.filter(isHistory);
  const count = (key: Group) => inScope.filter((t) => groupOf(t) === key).length;
  const candidates = tasks.filter(t =>
    (filter === 'all' || (filter === 'mine' ? actionable(t) && !t.historyOnly
      : filter === 'history' ? isHistory(t) : groupOf(t) === filter)) && matches(t, query),
  );
  const available = direct ? candidates.filter(t => t.direct) : candidates;
  const typeGroups = byType(available);
  const topics = new Map<string, number>();
  for (const row of available) {
    if (row.topic) topics.set(row.topic, (topics.get(row.topic) ?? 0) + 1);
  }
  if (selectedType && !typeGroups.has(selectedType) && !topics.has(selectedType)) typeGroups.set(selectedType, []);
  const mentioned = candidates.filter(t => inType(t) && t.direct);
  const typed = available.filter(inType);
  const checks = typed.filter(t => groupOf(t) === 'check');
  const tags = Array.from(new Set(checks.flatMap(issues)));
  const workView = filter === 'mine' && (board.enabled || !!board.followups?.length) &&
    board.followups !== undefined && !selectedType;
  const work = workView ? kind : 'any';
  const forWork = (id: string) => work === 'any' || work === id;
  const followups = (board.followups ?? []).filter(r => r.kind !== 'asset');
  const current = (workView || filter === 'all') && !selectedType && !issue
    ? followups.filter(r => [r.title, r.note, r.author, r.conversation, r.draft]
        .join(' ').toLowerCase().includes(query.trim().toLowerCase())) : [];
  const notes = current.filter(r => !direct || r.direct);
  const noteMatches = notes.filter(r => work === 'handled' ? r.state === 'done' :
    forWork(r.kind) && (filter === 'all' || (r.state === 'open' && !preparing(r))));
  const monthly = (filter === 'mine' || filter === 'all') && !query && !direct && !selectedType ? board.monthly : null;
  const monthDue = board.monthly?.status === 'ready' || board.monthly?.status === 'due';
  const openCount = selectedType ? 0 : followups.filter(r => r.state === 'open' && !preparing(r)).length + Number(monthDue);
  const results = issue ? checks.filter(t => issues(t).includes(issue)) : typed;
  const matched = workView ? orderByKind(results.filter(t => forWork(kindOf(t)))) : results;
  const amount = matched.length + noteMatches.length + Number(!!monthly && monthDue && forWork('report'));
  const mentions = mentioned.filter(t => forWork(kindOf(t))).length +
    current.filter(t => t.direct && forWork(t.kind) && t.state === 'open' && !preparing(t)).length;
  function renderRow(t: Task) {
    const token = t.id + ':' + t.version;
    return <Row key={t.id} task={t} open={enter}
      quick={workView && groupOf(t) === 'ready' ? {
        actions, active: preview === token, toggle: () => setPreview(preview === token ? '' : token),
      } : undefined}
      asset={board.followups?.find(r => r.kind === 'asset' && r.reviewId === t.id)} />;
  }
  const finals = matched.filter(t => groupOf(t) === 'ready');
  const start = finals[0] ?? matched.find(actionable);
  const resetScroll = () => {
    if (scroller.current) scroller.current.scrollTop = 0;
    lastTask.current = '';
    setPreview('');
  };
  function applyFilters(text: string) {
    setKind('any');
    setQuery(text);
    setIssue('');
    setDirect(false);
    collapse([]);
    resetScroll();
  }
  function chooseType(value: string) {
    setKind('any');
    setType(value);
    setIssue('');
    collapse([]);
    resetScroll();
  }
  function select(key: Filter) {
    setCategory(key);
    applyFilters('');
  }
  function enter(t: Task, finalsOnly = false, subset?: Task[]) {
    position.current = scroller.current?.scrollTop ?? 0;
    lastTask.current = t.id;
    const batch = subset ?? (finalsOnly ? finals : matched);
    const narrowed = finalsOnly || selectedType || issue || filter !== 'all' || direct || query.trim();
    open(t, narrowed ? { ids: new Set(batch.map(row => row.id)), type: selectedType, finalsOnly } : undefined);
  }

  const heading = filter === 'all' ? '全部任务' : filter === 'mine' ? '我的待办'
    : filter === 'history' ? '历史稿件' : titles[filter];
  const monthLink = monthly && (
    <Link className="month-link" to="/workbench?report=monthly" data-state={monthly.status}>
      <CalendarDays aria-hidden />
      <b>{Number(monthly.period.slice(5))} 月社媒月报</b>
      <span>
        {monthly.status === 'sent' ? '已提交' : monthly.status === 'preparing'
          ? '汇总中' : monthly.missing.length ? '待补 ' + monthly.missing.length + ' 项数据' : '数据已齐'}
        {' · '}{Number(monthly.due.slice(5,7))} 月 {Number(monthly.due.slice(8))} 日交给 Michelle
      </span>
      <strong>{monthly.status === 'ready' ? '审核月报' : monthly.status === 'sent'
        ? '查看月报' : monthly.status === 'due' ? '补齐数据' : '查看进展'}</strong>
      <ArrowRight aria-hidden />
    </Link>
  );
  const emptyInbox = filter === 'mine' && !direct && !mine.length;
  const retry = count('retry');
  const statusOption = (key: Group) => (
    <option key={key} value={key}>{titles[key]} · {count(key)}</option>
  );
  return (
    <div className="agenda" data-work={workView}>
      <section className="ag-page">
        <header className="ag-head">
          <div className="ag-title">
            <div className="ag-heading" title="切换待办、全部任务和记录">
              <h1>{heading}</h1>
              <span>{amount}</span>
              <ChevronDown aria-hidden />
              <select aria-label="切换任务分类" value={filter} onChange={e => select(e.target.value as Filter)}>
                <option value="mine">我的待办 · {mine.length + openCount}</option>
                {history.length > 0 && <option value="history">历史稿件 · {history.filter(inType).length}</option>}
                <option value="all">全部任务 · {inScope.length + (selectedType ? 0 : followups.length + Number(monthDue))}</option>
                <optgroup label="需要我处理">{groups.slice(0, 3).map(statusOption)}</optgroup>
                <optgroup label="进度与记录">{groups.slice(3).map(statusOption)}</optgroup>
              </select>
            </div>
            {((filter !== 'mine' && !query) || (history.length > 0 && filter === 'mine')) && (
              <button className="ag-history" onClick={() => {
                setType('');
                select(filter === 'mine' ? 'history' : 'mine');
              }}>
                {filter === 'mine' ? <>历史稿件 {history.length}</> : '返回待办'}
              </button>
            )}
            {retry > 0 && filter === 'mine' && (
              <button className="ag-retry" onClick={() => select('retry')}>
                <CircleAlert />处理异常 {retry}
              </button>
            )}
          </div>
          <div className="ag-tools">
            <div className="ag-search">
              <Search />
              <input
                value={query}
                aria-label="搜索全部任务"
                placeholder="搜索任务   /"
                aria-keyshortcuts="/"
                onChange={(e) => applyFilters(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape' && query) applyFilters('');
                }}
              />
              {query && (
                <button aria-label="清空搜索" onClick={() => applyFilters('')}>
                  <X />
                </button>
              )}
            </div>
            <label className="ag-type-select" data-active={!!selectedType}>
              <Files />
              <span>{selectedType || (workView ? '筛选译稿' : topics.size ? '类型与主题' : '任务类型')}</span>
              <ChevronDown />
              <select
                aria-label="筛选任务类型"
                value={selectedType}
                onChange={e => chooseType(e.target.value)}
              >
                <option value="">全部类型 · {available.length}</option>
                <optgroup label="任务类型">
                  {Array.from(typeGroups, ([type, rows]) => (
                    <option key={type} value={type}>{type} · {rows.length}</option>
                  ))}
                </optgroup>
                {topics.size > 0 && <optgroup label="社媒主题">
                  {Array.from(topics, ([topic, n]) => (
                    <option key={topic} value={topic}>{topic} · {n}</option>
                  ))}
                </optgroup>}
              </select>
            </label>
            <button
              className="ag-direct"
              aria-pressed={direct}
              onClick={() => {
                setDirect(!direct);
                setIssue('');
                collapse([]);
                resetScroll();
              }}
            >
              <AtSign />
              提到我 <b>{mentions}</b>
            </button>
          </div>
          {start && (
            <button className="ag-start" onClick={() => enter(start, finals.length > 0)}>
              {finals.length ? workView ? '审核译稿 ' + finals.length : '开始审核' : '开始处理'}
              <ArrowRight />
            </button>
          )}
        </header>
        <div className="ag-list" ref={scroller}>
          {workView ? (
            <WorkTypes tasks={results} followups={notes} value={kind}
              monthLink={monthLink} monthly={monthly}
              records={<RecordLinks count={count} select={select} />}
              start={rows => enter(rows[0], true, rows)}
              change={k => {
                setKind(k);
                resetScroll();
              }}
              renderTask={renderRow}
            />
          ) : <>
          {monthLink}
          {noteMatches.length > 0 && (
            <section className="wk-category"><h2>Slack 跟进</h2>
              <ul>{noteMatches.map(item => <FollowupRow item={item} key={item.id} />)}</ul>
            </section>
          )}
          {groups.map((key) => {
            const list = matched.filter((t) => groupOf(t) === key);
            const filterIssues = key === 'check' && (tags.length > 1 || !!issue);
            if (!list.length && !(key === 'check' && issue)) return null;
            const folded = collapsed.includes(key);
            const Icon = icons[key];
            const grouped = key === 'ready' && (!selectedType || topics.has(selectedType));
            return (
              <section key={key} className="ag-block" data-group={key} aria-label={titles[key]}>
                <div className="ag-section-head">
                  <h2>
                    <button
                      aria-expanded={!folded}
                      onClick={() =>
                        collapse(folded ? collapsed.filter(k => k !== key) : [...collapsed, key])
                      }
                    >
                      <Icon />
                      {key === 'ready' && list.every(t => t.completeOnly) ? '已译好，待审核和复制' : titles[key]}
                      <span>{list.length}</span>
                      <ChevronDown />
                    </button>
                  </h2>
                  {filterIssues && (
                    <label className="ag-issue-filter">
                      <ListFilter />{issue || '所有问题'}<ChevronDown />
                      <select
                        aria-label="按核对问题筛选"
                        value={issue}
                        onChange={e => {
                          setIssue(e.target.value);
                          collapse([]);
                          resetScroll();
                        }}
                      >
                        <option value="">所有问题</option>
                        {issue && !tags.includes(issue) && <option value={issue}>{issue} · 0</option>}
                        {tags.map(tag => (
                          <option key={tag} value={tag}>{tag} · {checks.filter(t => issues(t).includes(tag)).length}</option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
                {!folded && (grouped ? (
                  Array.from(reviewLanes(list), ([type, rows]) => {
                    return (
                      <div key={type} className="ag-subgroup">
                        <h3>
                          <button onClick={() => enter(rows[0], true, rows)} aria-label={'审核' + type + '，共 ' + rows.length + ' 项'}>
                            {type} <span>{rows.length}</span><ArrowRight aria-hidden />
                          </button>
                        </h3>
                        <ul>
                          {rows.map(renderRow)}
                        </ul>
                      </div>
                    );
                  })
                ) : (
                  <ul>
                    {list.map(renderRow)}
                  </ul>
                ))}
              </section>
            );
          })}
          {!matched.length && !noteMatches.length && (
            <div className="empty">
              <Inbox />
              <h2>
                {!board.enabled
                  ? '连接 Slack 开始翻译'
                  : issue
                    ? '当前没有此类问题'
                    : selectedType
                      ? '当前范围没有' + selectedType
                      : emptyInbox
                        ? '暂时没有待办'
                        : tasks.length
                          ? '没有符合条件的任务'
                          : '暂时没有翻译任务'}
              </h2>
              {!board.enabled ? (
                <Link to="/slack" className="linkbtn">
                  前往 Slack <ArrowRight />
                </Link>
              ) : issue ? (
                <button className="sub" onClick={() => setIssue('')}>查看所有问题</button>
              ) : selectedType ? (
                <button className="sub" onClick={() => chooseType('')}>查看全部类型</button>
              ) : emptyInbox || tasks.length ? (
                <button className="sub" onClick={() => select('all')}>
                  查看全部任务
                </button>
              ) : (
                <button className="sub" onClick={scope}>
                  查看同步范围
                </button>
              )}
            </div>
          )}
          </>}
        </div>
      </section>
    </div>
  );
}
