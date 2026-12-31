import { useEffect, useRef, useState } from 'react';
import { useBeforeUnload, useBlocker, useLocation } from 'react-router-dom';
import { CheckCheck, ChevronLeft, CircleAlert, Clock3, SlidersHorizontal } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { PageActions } from '@/components/layout/HeaderSlot';
import { ApiErrorWrapper } from '@/shared/api/client';
import { Agenda, type ReviewBatch } from './Agenda';
import { useReviewRoute } from './deskRoute';
import { orderedTasks, nextAction, groupOf, titles, taskType, actionable } from './taskGroups';
import { Sidebar } from './Sidebar';
import { Panels, type Modal } from './Panels';
import { Reader } from './Reader';
import { Monthly } from './Monthly';
import { DeliveryDesk } from './DeliveryDesk';
import {
  boardKey,
  detailKey,
  canCopyDraft,
  confirmCopy,
  displayTime,
  CopyFailure,
  loadBoard,
  loadItem,
  type ReviewSummary,
  updateItem,
  type Draft,
  type Format,
  type ReviewBoard,
  type ReviewItem,
  type ReviewOp,
} from './api';
import './review.css';
import './editor.css';
import './agenda.css';


const discard = () => window.confirm('还没保存的修改将被丢弃，确认离开？');
function usePreference(key: string, fallback: boolean) {
  const [value, set] = useState(() => {
    try {
      return (localStorage.getItem(key) ?? String(fallback)) === 'true';
    } catch {
      return fallback;
    }
  });
  return [
    value,
    (v: boolean) => {
      set(v);
      try {
        localStorage.setItem(key, String(v));
      } catch {
        /* In-memory preferences still work. */
      }
    },
  ] as const;
}

export function ReviewDesk() {
  const params = new URLSearchParams(useLocation().search);
  return params.get('report') === 'monthly' ? <Monthly /> : <TranslationDesk />;
}

function TranslationDesk() {
  const location = useLocation();
  const board = useQuery({
    queryKey: boardKey,
    queryFn: ({ signal }) => loadBoard(signal),
    retry: false,
    staleTime: 0,
    refetchInterval: (q) =>
      q.state.data?.items.some((i) => !i.blocked && (i.revising || i.proof?.status === 'pending')) ? 3500 : 12000,
    refetchOnWindowFocus: true,
  });
  if (!board.data)
    return (
      <div className="review-desk workspace">
        <div className="empty">
          {board.isError ? (
            <>
              <h2>暂时无法读取译文列表</h2>
              <p>{board.error.message}</p>
              <button className="sub" onClick={() => void board.refetch()}>
                重试
              </button>
            </>
          ) : (
            <p>正在读取译文…</p>
          )}
        </div>
      </div>
    );
  const params = new URLSearchParams(location.search);
  if (board.data.workspace && !(params.get('mode') === 'compare' && params.has('review')))
    return <DeliveryDesk key={board.data.workspace.owner} board={board.data} fetching={board.isFetching} failed={board.isError} />;
  return <Workspace key={params.get('review') || ''} board={board.data} fetching={board.isFetching} failed={board.isError} />;
}

type Editing = { original: ReviewItem; draft: Draft };

function Workspace({ board, fetching, failed }: { board: ReviewBoard; fetching: boolean; failed: boolean }) {
  const client = useQueryClient();
  const { items, sync, enabled } = board;
  const { selection, select, batch } = useReviewRoute();
  const tasks = orderedTasks(items);
  const [modal, show] = useState<Modal | null>(null);

  const [editing, edit] = useState<Editing | null>(null);
  const [busy, wait] = useState(false);
  const [include, setInclude] = usePreference('leaf.review.includeTitle', false);
  const [preference, setAutoNext] = usePreference('leaf.review.autoNext', true);
  const autoNext = !board.workspace && preference;
  const format = include ? 'both' : 'body';
  const lock = useRef(false);
  const selected = tasks.find((t) => t.id === selection);
  const category = selected && groupOf(selected);
  const indexed = new Map(tasks.map(t => [t.id, t]));
  const batchTasks = batch
    ? Array.from(batch.ids, id => indexed.get(id)).filter(
        (t): t is NonNullable<typeof t> =>
          !!t && (!batch.type || batch.type === taskType(t) || batch.type === t.topic) &&
          // Preserve the selected on-screen order, but skip a draft if it now needs a decision.
          (!batch.finalsOnly || t.id === selection || groupOf(t) === 'ready'),
      )
    : selection ? tasks.filter(t => t.id === selection)
      : tasks.filter(t => !t.historyOnly || !actionable(t));
  const rows = batchTasks.filter((t) => groupOf(t) === category);
  const detail = useQuery({
    queryKey: detailKey(selected?.id ?? '', selected?.version ?? ''),
    enabled: !!selected && !editing,
    queryFn: ({ signal }) => loadItem(selected!.id, signal),
    refetchInterval: (q) =>
      !q.state.data?.blocked && (q.state.data?.revising || q.state.data?.proof?.status === 'pending') ? 3500 : 12000,
    retry: false,
    staleTime: 10000,
    gcTime: 60000,
  });
  const item =
    editing?.original ??
    (detail.data && {
      ...detail.data,
      proof:
        selected?.version === detail.data.version && selected.proof?.status === 'pending'
          ? selected.proof
          : detail.data.proof,
      editor: detail.data.editor ?? (selected?.version === detail.data.version ? selected.editor : undefined),
    });
  const conflict =
    !!editing &&
    (editing.original.version !== selected?.version ||
      editing.original.id !== selected?.id ||
      selected?.proof?.status === 'pending');
  const dirty =
    !!editing &&
    (editing.draft.title !== editing.original.title || editing.draft.body !== editing.original.body);
  useBeforeUnload((e) => {
    if (dirty) {
      e.preventDefault();
      e.returnValue = '';
    }
  });
  const blocker = useBlocker(() => dirty && !discard());
  useEffect(() => {
    if (blocker.state === 'blocked') blocker.reset();
  }, [blocker]);
  const filling =
    enabled && (sync.history_complete < sync.conversations || sync.threads_complete < sync.threads);
  const checked = sync.recent_sync ?? sync.last_sync;
  const unsynced = failed || !enabled || !checked || sync.recent_delayed || !!sync.error || !!sync.gaps || filling;
  const syncLabel = !enabled ? '连接 Slack' : failed || sync.error || sync.gaps
    ? '检查同步' : sync.recent_delayed ? 'Slack 同步延迟' : filling ? 'Slack 补齐中' : unsynced ? '等待同步' : 'Slack 已同步';
  const refresh = () => {
    void client.invalidateQueries({ queryKey: boardKey });
    if (selected) void client.invalidateQueries({ queryKey: ['review-detail', selected.id] });
  };
  const leaveEdit = () => {
    if (dirty && !discard()) return false;
    edit(null);
    return true;
  };
  function choose(t?: ReviewSummary, scope?: ReviewBatch) {
    if (lock.current) return;
    // Router navigation also goes through the dirty-edit blocker (including browser Back).
    select(t?.id, scope);
  }
  const next = nextAction(batchTasks, selection);
  function skip() {
    choose(next);
    if (!next) toast('已保留，稍后再看');
  }
  async function store(updated: ReviewItem) {
    await client.cancelQueries({ queryKey: boardKey });
    client.setQueryData(detailKey(updated.id, updated.version), updated);
    client.setQueryData<ReviewBoard>(
      boardKey,
      (old) =>
        old && {
          ...old,
          items: old.items.map((i) => (i.id === updated.id ? updated : i)),
        },
    );
    void client.invalidateQueries({ queryKey: boardKey });
  }
  async function run(work: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    wait(true);
    try {
      await work();
    } catch (e) {
      if (e instanceof CopyFailure) show({ type: 'copy', text: e.text });
      else {
        toast.error(e instanceof Error ? e.message : '操作未完成，请刷新后再试');
        if (e instanceof ApiErrorWrapper && e.status === 409) refresh();
      }
    } finally {
      lock.current = false;
      wait(false);
    }
  }
  function change(target: ReviewItem, op: ReviewOp, draft?: Draft | { instruction: string }) {
    if (op === 'undo_proof' && !window.confirm('还原校对前的标题和正文？还原后由你决定如何处理。')) return;
    if (op === 'restore' && !window.confirm('恢复自动译稿会替换当前手动修改，确认恢复？')) return;
    if (op === 'adopt' && !window.confirm('确认用新建议稿替换当前版本？')) return;
    void run(async () => {
      const updated = await updateItem(target, op, draft);
      await store(updated);
      edit(null);
      select(op === 'ignore' ? next?.id : updated.id);
      if (op === 'rewrite') return; // The in-place status tracks the job, including early failures.
      toast.success(
        {
          edit: '修改已保存',
          reopen: '已重新放回待审核，剪贴板内容不变',
          ignore: '已收起',
          resolve: '已核对',
          retry: target.shelved ? '已恢复原稿' : '已请求补做',
          retry_proof: '已重新提交自动校对',
          undo_proof: '已还原校对前稿件',
          adopt: '已采用新建议稿',
          restore: '已恢复自动译稿',
          copy: '已确认',
          accept_revision: '已采用改稿',
          dismiss_revision: target.revising ? '已取消改稿' : '已保留当前稿',
          undo_revision: '已恢复改稿前的版本',
        }[op],
      );
    });
  }
  function save() {
    if (!editing || conflict) return;
    const title = editing.draft.title.trim(),
      body = editing.draft.body.trim();
    if (!title || !body) {
      toast.error('请保留标题和正文');
      return;
    }
    change(editing.original, 'edit', { title, body });
  }
  function shelve(target: ReviewItem) {
    if (!target.completeOnly || target.state !== 'ready' || !canCopyDraft(target)) return;
    void run(async () => {
      const updated = await updateItem(target, 'ignore');
      await store(updated);
      toast.success('已收起，原稿仍可恢复', {
        duration: 7000,
        action: { label: '撤销', onClick: () => {
          void run(async () => { await store(await updateItem(updated, 'retry')); });
        } },
      });
    });
  }
  function copy(f: Format, target = item) {
    if (!target || editing || !canCopyDraft(target)) return;
    void run(async () => {
      const updated = await confirmCopy(target, f);
      if (f === 'title') {
        toast.success('已单独复制标题，审核状态未改变');
        return;
      }
      if (target.state === 'done') {
        toast.success('已再次复制');
        return;
      }
      client.setQueryData(['last-review-copy'], { id: updated.id, version: updated.version });
      await store(updated);
      if (selection) select(autoNext ? next?.id : updated.id);
      toast.success('已确认并复制' + (f === 'both' ? '标题和正文' : '正文'), {
        duration: 6500,
        id: 'review-copy',
        action: {
          label: '撤销',
          onClick: () => {
            void run(async () => {
              const reopened = await updateItem(updated, 'reopen');
              await store(reopened);
              toast.success('已撤销审核记录，剪贴板内容不变');
            });
          },
        },
      });
    });
  }
  useEffect(() => {
    function keydown(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing || e.repeat || modal || busy || e.altKey ||
          document.querySelector('[role="dialog"],dialog[open]')) return;
      const typing = e.target instanceof HTMLElement &&
        (e.target.isContentEditable || !!e.target.closest('input,textarea,select,[role="textbox"]'));
      if (e.metaKey || e.ctrlKey) {
        if (e.key !== 'Enter' || !selection || (typing && !editing)) return;
        e.preventDefault();
        if (editing) save();
        else copy(format);
        return;
      }
      if (typing || editing || e.shiftKey) return;
      if (!selection && e.key === '/') {
        e.preventDefault();
        document.querySelector<HTMLInputElement>('.ag-search input')?.focus();
      } else if (selection && e.key === 'Escape') {
        e.preventDefault();
        choose();
      } else if (selection && (e.key === 'j' || e.key === 'k') && rows.length > 1) {
        const at = rows.findIndex(r => r.id === selection);
        if (at < 0) return;
        e.preventDefault();
        choose(rows[(at + (e.key === 'j' ? 1 : -1) + rows.length) % rows.length]);
      }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  });
  return (
    <div className="review-desk workspace">
      <PageActions>
        <button
          className="leaf-sync"
          aria-label={syncLabel + '，同步与审核设置'}
          title={checked ? '最近检查新消息 ' + displayTime(checked) + ' · 同步与审核设置' : '同步与审核设置'}
          onClick={() => show({ type: 'scope' })}
        >
          {filling && !failed && !sync.error && !sync.gaps && !sync.recent_delayed ? (
            <Clock3 />
          ) : unsynced ? (
            <CircleAlert className="text-amber-700" />
          ) : (
            <i aria-hidden />
          )}
          <span>{syncLabel}</span>
          <SlidersHorizontal aria-hidden />
        </button>
      </PageActions>
      {!failed && enabled && sync.recent_delayed && (
        <div role="status" className="warning">
          Slack 新消息同步延迟，当前显示已保存的任务。后台会自动重试。
          <button type="button" className="linkbtn" onClick={() => show({ type: 'scope' })}>查看同步状态</button>
        </div>
      )}
      {failed && (
        <div role="alert" className="warning">
          列表暂时无法刷新，正在显示上次的结果。
          <button className="linkbtn" onClick={refresh}>
            重试
          </button>
        </div>
      )}
      {!selection && <Agenda
        tasks={tasks}
        board={board}
        actions={{ busy, include, setInclude, copy: (target, f) => copy(f, target), shelve }}
        open={choose}
        scope={() => show({ type: 'scope' })}
      />}
      {selection && (
        <div className="dashboard">
          <Sidebar
            tasks={batchTasks}
            board={board}
            selected={selection}
            choose={choose}
            busy={busy}
            fetching={fetching}
            scope={() => show({ type: 'scope' })}
            refresh={refresh}
          />
          <section className="main">
            <div className="mobile mbar">
              <button className="linkbtn" onClick={() => choose()}>
                <ChevronLeft />
                返回列表
              </button>
              <small>
                {category && titles[category]} · {rows.findIndex((i) => i.id === selected?.id) + 1} /{' '}
                {rows.length}
              </small>
            </div>
            {item ? (
              <Reader
                key={item.id}
                item={item}
                busy={busy}
                edit={editing?.draft ?? null}
                conflict={conflict}
                setEdit={(draft) => edit(draft ? { original: item, draft } : null)}
                cancelEdit={leaveEdit}
                save={save}
                source={(index) => show({ type: 'source', item, index })}
                format={format}
                setFormat={(f) => setInclude(f === 'both')}
                copy={copy}
                act={(op) => change(item, op)}
                rewrite={(instruction) => change(item, 'rewrite', { instruction })}
                skip={skip}
                hasNext={!!next}
                refresh={refresh}
                autoNext={autoNext}
              />
            ) : selected ? (
              <div className="empty">
                {detail.isError ? (
                  <>
                    <p>{detail.error.message}</p>
                    <button className="sub" onClick={refresh}>
                      重试
                    </button>
                  </>
                ) : (
                  <p>正在读取译稿…</p>
                )}
              </div>
            ) : (
              <div className="empty">
                <div className="sign">
                  <CheckCheck />
                </div>
                <h2>这篇译稿已不在任务列表中</h2>
                <button className="sub" onClick={() => choose()}>
                  返回列表
                </button>
              </div>
            )}
          </section>
        </div>
      )}
      {modal && (
        <Panels
          key={modal.type}
          modal={modal}
          board={board}
          show={show}
          autoNext={autoNext}
          setAutoNext={setAutoNext}
          refresh={refresh}
          fetching={fetching}
        />
      )}
    </div>
  );
}
