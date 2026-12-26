import { useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Archive,
  Files,
  FileText,
  Image,
  MessagesSquare,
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
  RefreshCw,
  ScanSearch,
  Search,
  Sparkles,
  X,
  type LucideIcon,
} from 'lucide-react';
import {
  actionable,
  byType,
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
import { displayTime, type ReviewBoard, type ReviewSummary as Task } from './api';
import { SlackMark } from './Artwork';

const typeIcons: Record<string, LucideIcon> = {
  图文帖: Image, 文字帖: FileText, 长文翻译: Newspaper, 转发配文: Repeat2, 回复文案: MessagesSquare,
  视频配文: Video, 音频配文: AudioLines,
};
export type ReviewBatch = { ids: Set<string>; type: string };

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
  refresh: () => void;
  scope: () => void;
  fetching: boolean;
};
type Filter = Group | 'all' | 'mine';
function Row({ task: t, index, open }: { task: Task; index: number; open: Props['open'] }) {
  const [expanded, toggle] = useState(false);
  const group = groupOf(t);
  const prompt = promptFor(t);
  const context = Array.from(
    new Set(
      t.proof
        ? [t.editor?.summary.trim(), t.proof.note, ...(t.proof.changes ?? []), ...(t.proof.options ?? [])]
        : [t.editor?.summary, ...(t.editor?.findings ?? []), ...(t.warnings ?? [])],
    ),
  ).filter((note) => note && note !== prompt);
  const when = t.state === 'done' ? t.copied_at : t.postedAt;
  return (
    <li data-task={t.id} className="ag-task">
      <div className="ag-entry">
        <button className="ag-open" onClick={() => open(t)}>
          <span className="ag-id">{String(index).padStart(2, '0')}</span>
          <span className="ag-what">
            <strong>{t.title || '待提取标题'}</strong>
            <span className="ag-origin">
              {t.direct && <b>@我</b>}
              {t.who && <span title={t.who}>{t.who}</span>}
              {t.channel && <span title={'#' + t.channel}>#{t.channel}</span>}
            </span>
            <span className="ag-meta">
              <time title={t.state === 'done' ? '复制时间' : t.postedAt ? '原帖时间' : '更新时间'}>
                {displayTime(when || t.updated)}
              </time>
              <span>
                {taskType(t)}
                {t.chars > 0 && ' · ' + t.chars + ' 字'}
              </span>
              {t.manual && <span>保留手改</span>}
              {t.due && actionable(t) ? <b>排期 {displayTime(t.due)}</b> : null}
            </span>
          </span>
          <span className="ag-prompt">
            {group === 'check' && (
              <span className="ag-issues">
                {issues(t).map((tag) => (
                  <b key={tag}>{tag}</b>
                ))}
              </span>
            )}
            <span>
              {group === 'ready' &&
                (t.proof?.status === 'verified' || (!t.editor?.focus && t.editor?.summary)) && (
                  <strong className="ag-review-call">{proofBrief(t)?.label || '通读终稿'}</strong>
                )}
              {prompt}
            </span>
          </span>
          <span className="ag-link">
            {actionLabel(t)}
            <ArrowRight />
          </span>
        </button>
        <button
          className="ag-more"
          aria-expanded={expanded}
          title={expanded ? '收起详情' : '展开详情'}
          aria-label={(expanded ? '收起详情 · ' : '展开详情 · ') + t.title}
          onClick={() => toggle(!expanded)}
        >
          <ChevronDown />
        </button>
      </div>
      {expanded && (
        <div className="ag-extra">
          <div>
            <b>任务来源</b>
            <span>
              {[t.who, t.channel && '#' + t.channel].filter(Boolean).join(' · ') || 'Slack'} ·{' '}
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
              {cues[group]}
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

export function Agenda({ tasks, board, active, open, refresh, scope, fetching }: Props) {
  const [category, setCategory] = useState<Filter>('mine');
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
  const inType = (t: Task) => !selectedType || taskType(t) === selectedType;
  const inScope = tasks.filter(inType);
  const mine = inScope.filter(actionable);
  const count = (key: Group) => inScope.filter((t) => groupOf(t) === key).length;
  const checks = tasks.filter((t) => groupOf(t) === 'check');
  const tags = Array.from(new Set(checks.flatMap(issues)));
  const candidates = tasks.filter(
    (t) =>
      (filter === 'all' || (filter === 'mine' ? actionable(t) : groupOf(t) === filter)) &&
      (!issue || issues(t).includes(issue)) &&
      matches(t, query),
  );
  const available = direct ? candidates.filter(t => t.direct) : candidates;
  const typeGroups = byType(available);
  if (selectedType && !typeGroups.has(selectedType)) typeGroups.set(selectedType, []);
  const mentioned = candidates.filter(t => inType(t) && t.direct);
  const matched = available.filter(inType);
  const start = matched.find(actionable);
  const resetScroll = () => {
    if (scroller.current) scroller.current.scrollTop = 0;
    lastTask.current = '';
  };
  function applyFilters(text: string, tag = '') {
    setQuery(text);
    setIssue(tag);
    setDirect(false);
    collapse([]);
    resetScroll();
  }
  function chooseType(value: string) {
    setType(value);
    collapse([]);
    resetScroll();
  }
  function select(key: Filter, tag = '') {
    setCategory(key);
    applyFilters('', tag);
  }
  function enter(t: Task) {
    position.current = scroller.current?.scrollTop ?? 0;
    lastTask.current = t.id;
    const narrowing = selectedType || (filter !== 'all' && filter !== 'mine') || direct || !!query.trim();
    open(t, narrowing ? { ids: new Set(matched.map(row => row.id)), type: selectedType } : undefined);
  }
  function nav(key: Filter, label: string, total: number, Icon: LucideIcon) {
    return (
      <button
        key={key}
        data-group={key}
        className="ag-nav"
        aria-pressed={!issue && filter === key}
        onClick={() => select(key)}
      >
        <Icon />
        <span>{label}</span>
        <b>{total}</b>
      </button>
    );
  }
  const { sync } = board;
  const heading = issue || (filter === 'all' ? '全部任务' : filter === 'mine' ? '我的待办' : titles[filter]);
  const emptyInbox = filter === 'mine' && !direct && !mine.length;
  const overview = (filter === 'mine' || filter === 'all') && !query.trim() && !direct;
  const totals = [
    ['ready', '待审核'],
    ['compare', '待选稿'],
    ['check', '待决定'],
    ['retry', '异常'],
    ['working', '处理中'],
    ['paused', '暂缓'],
  ] as const;
  const summary = overview
    ? totals
        .map(([key, caption]) => ({ key, caption, total: matched.filter((t) => groupOf(t) === key).length }))
        .filter(({ total }) => total > 0)
    : [];
  return (
    <div className="agenda">
      <aside className="ag-rail">
        <nav aria-label="任务分类">
          {nav('mine', '我的待办', mine.length, ListFilter)}
          {nav('all', '全部任务', inScope.length, Inbox)}
          {mine.length > 0 && <h2>需要你处理</h2>}
          {groups.slice(0, 3).map((key) => count(key) > 0 && nav(key, titles[key], count(key), icons[key]))}
          {typeGroups.size > 0 && (
            <div className="ag-types">
              <h2>任务类型</h2>
              {Array.from(typeGroups, ([type, rows]) => {
                const TypeIcon = typeIcons[type] ?? FileText;
                return (
                  <button
                    key={type}
                    className="ag-nav"
                    data-type={type}
                    aria-pressed={selectedType === type}
                    onClick={() => chooseType(type === selectedType ? '' : type)}
                  >
                    <TypeIcon />
                    {type}
                    <b>{rows.length}</b>
                  </button>
                );
              })}
            </div>
          )}
          <h2>进度与记录</h2>
          {groups
            .slice(3)
            .map(
              (key) => (key !== 'retry' || count(key) > 0) && nav(key, titles[key], count(key), icons[key]),
            )}
        </nav>
        {tags.length > 1 && (
          <div className="ag-tags">
            <h2>按问题查看</h2>
            {tags.map((tag) => (
              <button
                key={tag}
                aria-pressed={issue === tag}
                onClick={() => select('check', issue === tag ? '' : tag)}
              >
                {tag}
                <span>{checks.filter((t) => issues(t).includes(tag)).length}</span>
              </button>
            ))}
          </div>
        )}
        <button className="ag-sync" onClick={scope}>
          <SlackMark />
          <span>
            <strong>{board.enabled ? 'Slack 数据范围' : '连接 Slack'}</strong>
            <small>
              {board.enabled
                ? sync.history_complete + ' 会话 · ' + sync.threads_complete + ' 讨论串'
                : '配置读取范围'}
            </small>
          </span>
          <ChevronRight />
        </button>
      </aside>
      <section className="ag-page">
        <header className="ag-head">
          <div>
            <div className="ag-heading">
              <h1>{heading}</h1>
              <ChevronDown aria-hidden="true" />
              <select
                aria-label="切换任务分类"
                value={filter}
                onChange={(e) => select(e.target.value as Filter)}
              >
                <option value="mine">我的待办 · {mine.length}</option>
                <option value="all">全部任务 · {inScope.length}</option>
                {groups.map((key) => (
                  <option key={key} value={key}>
                    {titles[key]} · {count(key)}
                  </option>
                ))}
              </select>
            </div>
            {!board.enabled ? (
              <p>尚未连接 Slack</p>
            ) : summary.length ? (
              <p className="ag-counts">
                {summary.map(({ key, caption, total }) => (
                  <button key={key} data-group={key} onClick={() => select(key)}>
                    {total} 篇{caption}
                  </button>
                ))}
              </p>
            ) : !emptyInbox ? (
              <p>共 {matched.length} 篇{issue && ' · 同一篇可能有多项问题'}</p>
            ) : null}
          </div>
          {start && (
            <button className="ag-start" onClick={() => enter(start)}>
              {groupOf(start) === 'ready' ? '开始审核' : '开始处理'}
              <ArrowRight />
            </button>
          )}
        </header>
        <div className="ag-tools">
          <div className="ag-search">
            <Search />
            <input
              value={query}
              aria-label="搜索全部任务"
              placeholder="搜索任务"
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
            <span>{selectedType || '任务类型'}</span>
            <ChevronDown />
            <select
              aria-label="筛选任务类型"
              value={selectedType}
              onChange={e => chooseType(e.target.value)}
            >
              <option value="">全部类型 · {available.length}</option>
              {Array.from(typeGroups, ([type, rows]) => (
                <option key={type} value={type}>{type} · {rows.length}</option>
              ))}
            </select>
          </label>
          <button
            className="ag-direct"
            aria-pressed={direct}
            onClick={() => {
              setDirect(!direct);
              collapse([]);
              resetScroll();
            }}
          >
            <AtSign />
            提到我 <b>{mentioned.length}</b>
          </button>
          {tags.length > 1 && (
            <label className="ag-mobile-filter">
              <ListFilter />
              <select
                aria-label="按核对问题筛选"
                value={issue}
                onChange={(e) => select('check', e.target.value)}
              >
                <option value="">所有问题</option>
                {tags.map((tag) => (
                  <option key={tag} value={tag}>
                    {tag}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            className="ag-refresh"
            title="刷新任务"
            aria-label="刷新任务"
            disabled={fetching}
            onClick={refresh}
          >
            <RefreshCw />
          </button>
        </div>
        <div className="ag-list" ref={scroller}>
          {matched.length > 0 && (
            <div className="ag-columns">
              <span>序号</span>
              <span>译稿与来源</span>
              <span>你需要做什么</span>
              <span>操作</span>
            </div>
          )}
          {groups.map((key) => {
            const list = matched.filter((t) => groupOf(t) === key);
            if (!list.length) return null;
            const folded = collapsed.includes(key);
            const Icon = icons[key];
            const first = matched.indexOf(list[0]);
            return (
              <section key={key} className="ag-block" data-group={key} aria-label={titles[key]}>
                <h2>
                  <button
                    aria-expanded={!folded}
                    onClick={() =>
                      collapse(folded ? collapsed.filter((k) => k !== key) : [...collapsed, key])
                    }
                  >
                    <ChevronDown />
                    <Icon />
                    <strong>{titles[key]}</strong>
                    <b>{list.length}</b>
                    <span>{cues[key]}</span>
                  </button>
                </h2>
                {!folded && (actionable(list[0]) && !selectedType ? (
                  Array.from(byType(list), ([type, rows]) => {
                    const TypeIcon = typeIcons[type] ?? FileText;
                    const offset = matched.indexOf(rows[0]);
                    return (
                      <div key={type} className="ag-subgroup">
                        <h3>
                          <button onClick={() => chooseType(type)} title={'只看' + type}>
                            <TypeIcon /> {type} <span>{rows.length} 篇</span>
                          </button>
                        </h3>
                        <ol start={offset + 1}>
                          {rows.map((t, i) => (
                            <Row key={t.id} task={t} index={offset + i + 1} open={enter} />
                          ))}
                        </ol>
                      </div>
                    );
                  })
                ) : (
                  <ol start={first + 1}>
                    {list.map((t, i) => (
                      <Row key={t.id} task={t} index={first + i + 1} open={enter} />
                    ))}
                  </ol>
                ))}
              </section>
            );
          })}
          {!matched.length && (
            <div className="empty">
              <Inbox />
              <h2>
                {!board.enabled
                  ? '连接 Slack 开始翻译'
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
        </div>
      </section>
    </div>
  );
}
