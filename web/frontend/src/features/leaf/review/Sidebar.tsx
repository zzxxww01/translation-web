import { useState } from 'react';
import { ChevronLeft, ChevronRight, CircleAlert, RefreshCw, Search, Workflow, X } from 'lucide-react';
import { Artwork } from './Artwork';
import { displayTime, tabNames, type ReviewBoard, type ReviewSummary, type Tab } from './api';

interface Props {
  board: ReviewBoard;
  tab: Tab;
  selected?: string;
  choose: (tab: Tab, id?: string) => void;
  close: () => void;
  flow: () => void;
  refresh: () => void;
  busy: boolean;
  fetching: boolean;
}

export function Sidebar({ board, tab, selected, choose, close, flow, refresh, busy, fetching }: Props) {
  const [query, setQuery] = useState('');
  const [search, showSearch] = useState(false);
  const items = board.items;
  const byState = (t: Tab) => items.filter((i) => i.state === t);
  const checks = byState('check'),
    ready = byState('ready');
  const filter = query.trim().toLowerCase();
  const shown = byState(tab).filter((i) =>
    [i.title, i.who, i.channel, i.reason].join(' ').toLowerCase().includes(filter),
  );
  const working = byState('working');
  const ignored = byState('ignored');
  const pick = (item: ReviewSummary) => {
    choose(item.state, item.id);
  };
  return (
    <aside className="sidebar">
      <div className="sidehead">
        <div className="between">
          <h1>译文列表</h1>
          <div className="row">
            <button
              className="icon"
              aria-label="搜索译文"
              title="搜索译文"
              onClick={() => {
                showSearch(!search);
                setQuery('');
              }}
            >
              <Search />
            </button>
            <button className="mobile sub" onClick={close}>
              <ChevronLeft />
              收起
            </button>
          </div>
        </div>
        <p>
          {ready.length ? '已备好 ' + ready.length + ' 篇译文' : '暂无待审核的译文'}
          {checks.length ? '，还有 ' + checks.length + ' 篇需你核对' : ''}
        </p>
      </div>
      {search && (
        <div className="finder">
          <Search />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="按标题或来源查找"
            placeholder="搜索标题、来源或要求"
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                showSearch(false);
                setQuery('');
              }
            }}
          />
          <button
            className="icon"
            aria-label="退出搜索"
            onClick={() => {
              showSearch(false);
              setQuery('');
            }}
          >
            <X />
          </button>
        </div>
      )}
      <div className="seg">
        {(['ready', 'check', 'done'] as const).map((key) => (
          <button
            key={key}
            data-key={key}
            disabled={busy}
            onClick={() => {
              setQuery('');
              choose(key);
            }}
            className={tab === key ? 'on' : ''}
            aria-pressed={tab === key}
          >
            {tabNames[key]}
            <b>{byState(key).length}</b>
          </button>
        ))}
      </div>
      <div className="scrollList" key={tab}>
        {(tab === 'working' || tab === 'ignored') && <h3>{tabNames[tab]}</h3>}
        {shown.map((item) => (
          <button
            key={item.id}
            className={selected === item.id ? 'ticket selected' : 'ticket'}
            disabled={busy}
            aria-pressed={selected === item.id}
            onClick={() => pick(item)}
          >
            <Artwork item={item} />
            <span className="details">
              <span className="between">
                <span className="type">
                  {item.kind}
                  {item.who ? ' · ' + item.who : ''}
                </span>
                <time>{displayTime(item.copied_at || item.updated)}</time>
              </span>
              <strong>{item.title}</strong>
              <small className={item.state === 'check' ? 'amber' : ''}>
                {['check', 'working', 'ignored'].includes(item.state) && item.progress
                  ? item.progress
                  : item.manual
                    ? '手动修改 · 已保存'
                    : (item.channel ? '# ' + item.channel + ' · ' : '') + item.chars + ' 字'}
              </small>
            </span>
          </button>
        ))}
        {!shown.length && (
          <div className="emptySm">{filter ? '未找到匹配项' : '暂无' + tabNames[tab] + '的译文'}</div>
        )}
        {tab === 'ready' && checks.length > 0 && !filter && (
          <button className="attn" disabled={busy} onClick={() => pick(checks[0])}>
            <CircleAlert />
            <span>
              <b>{checks[0].progress || '需要你核对'}</b>
              <small>{checks[0].title}</small>
            </span>
            <ChevronRight />
          </button>
        )}
      </div>
      <div className="tray-end">
        <div className="between">
          <button onClick={flow}>
            <Workflow />
            <b>自动翻译</b>
            <ChevronRight />
          </button>
          <button className="linkbtn" disabled={fetching || busy} onClick={refresh}>
            <RefreshCw />
            刷新状态
          </button>
        </div>
        <div className="muted">
          {board.enabled
            ? '已读取 ' + board.sync.threads_complete + ' / ' + board.sync.threads + ' 条讨论'
            : '尚未连接 Slack'}
          {working.length > 0 && <p>{working[0].progress || '正在处理译稿'}</p>}
        </div>
        <div className="between">
          <button
            className="linkbtn"
            disabled={busy}
            aria-pressed={tab === 'working'}
            onClick={() => {
              setQuery('');
              choose('working');
            }}
          >
            处理中 {working.length}
            <ChevronRight />
          </button>
          <button
            className="linkbtn"
            disabled={busy}
            aria-pressed={tab === 'ignored'}
            onClick={() => {
              setQuery('');
              choose('ignored');
            }}
          >
            已收起 {ignored.length}
            <ChevronRight />
          </button>
        </div>
      </div>
    </aside>
  );
}
