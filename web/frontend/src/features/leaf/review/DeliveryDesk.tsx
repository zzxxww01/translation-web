import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { AtSign, CalendarDays, ChevronLeft, ChevronRight, CircleAlert, Files, History, Mail, MessagesSquare, Newspaper,
  Search, SlidersHorizontal, Video, X } from 'lucide-react';
import { toast } from 'sonner';
import { PageActions } from '@/components/layout/HeaderSlot';
import { ApiErrorWrapper, apiClient } from '@/shared/api/client';
import { boardKey, CopyFailure, detailKey, displayTime, type Platform, type ReviewBoard, type ReviewItem,
  type Step, type Usage } from './api';
import { useAgendaView } from './deskRoute';
import { localProgress } from './localProgress';
import { kindOrder, workNames, type WorkFilter } from './taskGroups';
import { archiveDate, archiveYear, buildRows, filterRows, lanes, type Row } from './deliveryRows';
import { Panels, type Modal } from './Panels';
import { DeliveryContext } from './useDelivery';
import { Jump } from './DeliveryControls';
import { PostPane } from './PostPane';
import { ArticlePane, SupplementPane } from './ArticlePane';
import { MessagePane, ReportPane } from './MessagePane';
import { MediaPane } from './MediaPane';
import './delivery.css';

const icons = { post: Files, article: Newspaper, dm: Mail, channel: MessagesSquare, report: CalendarDays, media: Video, other: Files };
const date = (ts: number) => ts ? new Date(ts * 1000).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) : '';
function urgency(report: Row['report'], today: string) {
  if (!report || report.status === 'sent') return '';
  return report.due < today ? '已到期' : report.due === today ? '今天到期' : Number(report.due.slice(5, 7)) + ' 月 ' + Number(report.due.slice(8)) + ' 日交付';
}

function Contents({ row }: { row: Row }) {
  if (row.post) return <PostPane row={row} post={row.post} />;
  if (row.report) return <ReportPane row={row} report={row.report} />;
  if (row.supplement) return <SupplementPane row={row} supplement={row.supplement} />;
  if (!row.note) return null;
  if (row.kind === 'article' && row.output) return <ArticlePane row={row} note={row.note} output={row.output} />;
  if (row.kind === 'media' && row.output) return <MediaPane row={row} note={row.note} output={row.output} />;
  return <MessagePane row={row} note={row.note} />;
}

type Props = { board: ReviewBoard; fetching: boolean; failed: boolean };
export function DeliveryDesk(props: Props) {
  const filters = useAgendaView();
  const { category, kind, direct } = filters;
  return <Desk key={JSON.stringify([category, kind, direct, filters.edition, filters.year, filters.collection])} {...props} filters={filters} />;
}

function Desk({ board, fetching, failed, filters }: Props & { filters: ReturnType<typeof useAgendaView> }) {
  const client = useQueryClient();
  const { pathname, search, state } = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(search);
  const requested = params.get('review') || params.get('task');
  const { category, kind, direct, query, filterBy, edition, year, collection } = filters;
  const [modal, show] = useState<Modal | null>(null);
  const [busy, wait] = useState(false);
  const lock = useRef(false);
  const [destinations, setDestinations] = useState<Record<string, Platform>>({});
  const rows = buildRows(board, destinations);
  const matching = filterRows(rows, filters);
  const countKind = (type: WorkFilter) => filterRows(rows, { category, query, direct, kind: type, collection }).length;
  const inCollection = (type: WorkFilter) => !collection || type === 'post' || type === 'media';
  const recovered = filterRows(rows, { category: 'history', collection: 'social' }).length;
  const translated = filterRows(rows, { category: 'history', kind: 'article', edition: 'translated' }).length;
  const years = new Map<string, number>();
  if (category === 'history' && kind === 'article') {
    for (const row of rows) {
      if (row.note?.archiveKind !== 'library' || !row.date) continue;
      const y = archiveYear(row.date);
      years.set(y, 1 + (years.get(y) || 0));
    }
  }
  const [first] = useState(matching[0]?.id);
  const current = requested ? rows.find(r => r.id === requested || r.related?.id === requested ||
    (r.addendum && 'patch-' + r.addendum.version === requested))
    : matching.find(r => r.id === first) || matching[0];
  const outside = current && !matching.includes(current);
  const listed = outside ? [current, ...matching] : matching;
  const at = listed.findIndex(r => r.id === current?.id);
  const [originalOrder] = useState(() => new Set(listed.map(r => r.id)));
  const byId = new Map(listed.map(row => [row.id, row]));
  const ordered = Array.from(originalOrder, id => byId.get(id)).filter((r): r is Row => !!r);
  for (const row of listed) if (!originalOrder.has(row.id)) ordered.push(row);
  const position = ordered.findIndex(r => r.id === current?.id);
  const prev = ordered[position - 1];
  const next = ordered[position + 1];
  const searchBox = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const history = category === 'history';
  const day = new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' });
  const pending = filterRows(rows, {}).filter(r => ['attention', 'resume', 'ready'].includes(r.lane));
  const { sync, enabled } = board;
  const checked = sync.recent_sync ?? sync.last_sync;
  const incomplete = sync.history_complete < sync.conversations || sync.threads_complete < sync.threads;
  const syncLabel = !enabled ? '连接 Slack' : failed || sync.error || sync.gaps ? '检查同步'
    : sync.recent_delayed ? '同步延迟' : incomplete ? '正在补齐' : !checked ? '等待同步' : 'Slack 已同步';
  const healthy = syncLabel === 'Slack 已同步';
  function refresh() {
    void client.invalidateQueries({ queryKey: boardKey });
    if (current) void client.invalidateQueries({ queryKey: ['review-detail', current.id] });
  }
  function choose(row?: Row) {
    if (lock.current) return;
    const nextParams = new URLSearchParams(search);
    nextParams.delete('review');
    nextParams.delete('task');
    if (row) nextParams.set(row.post ? 'review' : 'task', row.id);
    void navigate({ pathname, search: nextParams.toString() }, { replace: !!requested, state });
  }

  useLayoutEffect(() => {
    const active = list.current?.querySelector<HTMLElement>('[aria-current=true]');
    if (active && list.current) {
      const rect = active.getBoundingClientRect();
      const box = list.current.getBoundingClientRect();
      if (rect.top < box.top || rect.bottom > box.bottom) active.scrollIntoView?.({ block: 'nearest' });
    }
  }, [current?.id, at]);
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (e.defaultPrevented || e.repeat || e.ctrlKey || e.metaKey || e.altKey || e.isComposing ||
          document.querySelector('dialog[open],[role=dialog]') || modal || busy) return;
      if (e.target instanceof HTMLElement && e.target.closest('input,textarea,select,[contenteditable]')) return;
      if (e.key === '/') { e.preventDefault(); searchBox.current?.focus(); }
      else if (e.key === 'Escape' && requested) choose();
      else if (e.key === 'j' && next) choose(next);
      else if (e.key === 'k' && prev) choose(prev);
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  });

  async function run(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    wait(true);
    try {
      await action();
    } catch (error) {
      if (error instanceof CopyFailure) show({ type: 'copy', text: error.text });
      else {
        toast.error(error instanceof Error ? error.message : '操作未完成，请刷新重试');
        if (error instanceof ApiErrorWrapper && error.status === 409) refresh();
      }
    } finally {
      lock.current = false;
      wait(false);
    }
  }

  async function record(row: Row, step: Step, stamp = row.steps[step]) {
    if (stamp === undefined) return;
    const { owner } = board.workspace!;
    const change = { key: row.id, platform: row.platform, step, stamp, owner };
    let usage: Usage;
    try {
      usage = owner === 'local' && !enabled ? localProgress(row.id, change)
        : await apiClient.post<Usage>('/review/usage', change, { retry: false });
    } catch {
      refresh();
      throw new Error(['published', 'later', 'view'].includes(step) ? '记录未保存，请重试' : '已取用，进度未能保存，可再次取用');
    }
    await client.cancelQueries({ queryKey: boardKey });
    client.setQueryData<ReviewBoard>(boardKey, old => !old?.workspace || old.workspace.owner !== owner ? old :
      { ...old, workspace: { ...old.workspace, usage: { ...old.workspace.usage, [row.id]: usage } } });
  }
  async function update(updated: ReviewItem) {
    await client.cancelQueries({ queryKey: boardKey });
    client.setQueryData(detailKey(updated.id, updated.version), updated);
    client.setQueryData<ReviewBoard>(boardKey, old => old && {
      ...old, items: old.items.map(item => item.id === updated.id ? updated : item),
      workspace: old.workspace && updated.delivery ? { ...old.workspace, posts: { ...old.workspace.posts, [updated.id]: updated.delivery } } : old.workspace,
    });
    void client.invalidateQueries({ queryKey: boardKey });
  }
  const controls = {
    board, busy, rows, run, refresh, record, update, choose, next: next && (() => choose(next)), show,
    destination: (row: Row, platform: Platform) => {
      setDestinations(all => ({ ...all, [row.id]: platform }));
      void run(() => record({ ...row, platform }, 'view', '1'));
    },
  };
  return <DeliveryContext.Provider value={controls}>
    <PageActions><button className="leaf-sync" onClick={() => show({ type: 'scope' })}
      title={checked ? '上次检查 ' + displayTime(checked) : syncLabel} aria-label={syncLabel + '，查看同步状态'}>
      {healthy ? <i aria-hidden /> : <CircleAlert />}<span>{syncLabel}</span><SlidersHorizontal />
    </button></PageActions>
    <div className="dl-desk" data-detail={!!requested}>
      <div className="dl-shell">
        <nav className="dl-queue" aria-label="工作任务">
          <div className="dl-today"><h1>{history ? '历史稿件' : '今日工作台'}</h1>
            <time>{new Date().toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'short' })}</time>
          </div>
          <label className="dl-search"><Search />
            <input aria-label="搜索全部任务" ref={searchBox} placeholder="搜原题、手改标题、作者或回复" value={query}
              onChange={e => filterBy({ query: e.target.value }, true)}
              onKeyDown={e => { if (e.key === 'Escape') { filterBy({ query: '' }, true); e.currentTarget.blur(); } }} />
            {query ? <button aria-label="清空搜索" onClick={() => filterBy({ query: '' }, true)}><X /></button> : <kbd>/</kbd>}
          </label>
          <div className="dl-filters">
            <select aria-label="筛选任务类型" value={kind} onChange={e => filterBy({ kind: e.target.value as WorkFilter })}>
              <option value="any">{history ? '全部类型' : '全部工作'} · {countKind('any')}</option>
              {kindOrder.filter(inCollection).map(k => <option value={k} key={k}>{workNames[k]} · {countKind(k)}</option>)}
              {kind === 'handled' && <option value="handled">已处理的跟进</option>}
            </select>
            <button aria-pressed={direct} onClick={() => filterBy({ direct: !direct })}><AtSign />提到我</button>
            <button aria-pressed={history} onClick={() => filterBy(history
              ? { category: 'mine', query: '' } : { category: 'history' })}>
              <History />{history ? '回今日' : '历史'}</button>
          </div>
          {(failed || !healthy || board.workspace?.unavailable) && <button className="dl-warning" onClick={() => show({ type: 'scope' })}>
            {failed ? '刷新失败，显示上次结果' : board.workspace?.unavailable ? '部分版本暂不可用' : syncLabel} · 查看详情</button>}
          <div className="dl-kinds" aria-label="常用工作类型">
            {([['post', '帖子'], ['article', '长文'], ['media', '音视频'], ['dm', '私信'], ['channel', '频道']] as const)
              .filter(([type]) => inCollection(type))
              .map(([type, label]) => {
                const count = countKind(type);
                return <button key={type} aria-pressed={kind === type} onClick={() => filterBy({ kind: kind === type ? 'any' : type })}>
                  {label}{!!count && <span>{count}</span>}
                </button>;
              })}
          </div>
          {history && !!recovered && ['any', 'post', 'media'].includes(kind) &&
            <div className="dl-kinds dl-editions" role="group" aria-label="社媒历史分类">
              <button aria-pressed={!collection} onClick={() => filterBy({ collection: undefined, kind: 'any' })}>全部历史</button>
              <button aria-pressed={!!collection} onClick={() => filterBy({ collection: 'social' })}>
                社媒补稿<span>{filterRows(rows, { ...filters, collection: 'social' }).length}</span>
              </button>
            </div>}
          {history && kind === 'article' && <div className="dl-kinds dl-editions" role="group" aria-label="历史长文分类">
            {([[undefined, '全部'], ['translated', '新补译'], ['saved', '留存稿'], ['restored', '已发修复'], ['library', '往期']] as const)
              .filter(([value]) => value !== 'library' || years.size || edition === value)
              .map(([value, label]) => <button key={label} aria-pressed={edition === value}
                onClick={() => filterBy({ edition: value, year: undefined })}>
                {label}<span>{filterRows(rows, { ...filters, edition: value, year: undefined }).length}</span>
              </button>)}
          </div>}
          {edition === 'library' && <div className="dl-filters dl-years">
            <select aria-label="往期原文年份" value={year || ''} onChange={e => filterBy({ year: e.target.value || undefined })}>
              <option value="">全部年份</option>
              {year && !years.has(year) && <option value={year}>{year} 年 · 0</option>}
              {[...years.keys()].sort().reverse().map(y => <option value={y} key={y}>{y} 年 · {years.get(y)}</option>)}
            </select>
            <span>按原文日期归档 · 不占今日待办</span>
          </div>}
          {outside && <button className="dl-warning" onClick={() => choose()}>当前稿件在筛选范围外 · 返回原列表</button>}
          <div ref={list} className="dl-list">
            {(Object.keys(lanes) as Row['lane'][]).map(lane => {
              const group = listed.filter(r => r.lane === lane);
              if (!group.length) return null;
              return <section key={lane}>
                <h3>{lanes[lane]} <span>{group.length}</span></h3>
                {group.map(r => {
                  const Icon = icons[r.kind];
                  const due = urgency(r.report, day);
                  return <button key={r.id} data-id={r.id} data-lane={r.lane} className="dl-row" aria-current={r.id === current?.id}
                    title={r.title + ' · ' + r.action} onClick={() => choose(r)}>
                    <span><Icon />{r.tag}{r.direct && <b>@我</b>}<small>{due || (r.history ? archiveDate(r.date) : date(r.date))}</small></span>
                    <strong>{r.title}</strong>
                    <span>{r.source && <em>{r.source}</em>}<small>{r.action}</small></span>
                  </button>;
                })}
              </section>;
            })}
            {!listed.length && <div className="dl-empty"><p>没有匹配的任务</p>
              <button onClick={() => filterBy({ category: 'mine', direct: false, kind: 'any', query: '' })}>查看今日工作</button></div>}
          </div>
          {!history && <div className="dl-count">{pending.length} 项待跟进或审核
            <button onClick={() => filterBy({ category: 'history', kind: 'article', direct: false, query: '' })}>历史长文</button>
            {!!translated && <button onClick={() => filterBy({ category: 'history', kind: 'article', edition: 'translated',
              direct: false, query: '' })}>新补译 {translated}<ChevronRight /></button>}
          </div>}
        </nav>
        <section className="dl-reader" aria-label="审核与复制">
          <div className="dl-toolbar">
            <button className="dl-back" onClick={() => choose()}><ChevronLeft />任务列表</button>
            <span className="dl-place">{current ? lanes[current.lane] : '工作台'}{at >= 0 && ' · ' + (at + 1) + ' / ' + listed.length}</span>
            <Jump url={current?.post?.slack_url || current?.note?.url}>
              {current?.note?.url?.startsWith('https://') ? '查看来源' : 'Slack 原文'}</Jump>
            <button title="上一项 (K)" aria-label="上一项" disabled={!prev || busy} onClick={() => choose(prev)}><ChevronLeft /></button>
            <button title="下一项 (J)" aria-label="向后浏览" disabled={!next || busy} onClick={() => choose(next)}><ChevronRight /></button>
          </div>
          {current ? <Contents key={current.id} row={current} /> : <div className="dl-empty">
            <p>{requested ? '这条任务已更新或不可见' : '没有待审核的任务'}</p>
            <button onClick={() => filterBy({ category: 'mine', direct: false, query: '', kind: 'any' })}>返回工作台</button>
          </div>}
        </section>
      </div>
    </div>
    {modal && <div className="review-desk"><Panels modal={modal} board={board} show={show}
      autoNext={false} setAutoNext={() => {}} refresh={refresh} fetching={fetching} /></div>}
  </DeliveryContext.Provider>;
}
