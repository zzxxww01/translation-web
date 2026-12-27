import { useLayoutEffect, useRef } from 'react';
import { ArrowLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { groups, groupOf, taskType, promptFor, titles, workFor } from './taskGroups';
import type { ReviewBoard, ReviewSummary } from './api';

interface Props {
  tasks: ReviewSummary[];
  board: ReviewBoard;
  selected: string;
  choose: (task?: ReviewSummary) => void;
  scope: () => void;
  refresh: () => void;
  busy: boolean;
  fetching: boolean;
}

export function Sidebar({ tasks, board, selected, choose, scope, refresh, busy, fetching }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const active = tasks.find((t) => t.id === selected);
  const category = active && groupOf(active);
  useLayoutEffect(() => {
    ref.current?.querySelector('[aria-current="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [selected, category]);
  return (
    <aside className="sidebar">
      <div className="between">
        <button className="ag-back" disabled={busy} onClick={() => choose()}>
          <ArrowLeft />
          返回列表
        </button>
        <button className="icon" aria-label="刷新状态" disabled={fetching || busy} onClick={refresh}>
          <RefreshCw />
        </button>
      </div>
      <div className="scrollList" ref={ref}>
        {groups.map((key) => {
          const items = tasks.filter((t) => groupOf(t) === key);
          if (!items.length) return null;
          return (
            <section key={key} data-group={key}>
              <h3>
                {titles[key]} <span>{items.length}</span>
              </h3>
              {items.map((t) => (
                <button key={t.id} aria-current={t.id === selected} disabled={busy} onClick={() => choose(t)}>
                  <strong>{t.title}</strong>
                  <span>
                    {key === 'ready' ? workFor(t).action + ' · ' + t.chars + ' 字' : taskType(t) + ' · ' + promptFor(t)}
                    {!!t.missingFiles && ' · ' + t.missingFiles + ' 个附件不可用'}
                  </span>
                </button>
              ))}
            </section>
          );
        })}
      </div>
      <button className="ag-coverage" onClick={scope}>
        {board.enabled
          ? '已读取 ' + board.sync.threads_complete + ' / ' + board.sync.threads + ' 条讨论'
          : '尚未连接 Slack'}{' '}
        <ChevronRight />
      </button>
    </aside>
  );
}
