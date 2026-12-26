import { useEffect, useRef, useState } from 'react';
import { Link, useBeforeUnload, useBlocker } from 'react-router-dom';
import { ArrowRight, CheckCheck, ChevronLeft, CircleAlert, Clock3, ListChecks, Workflow } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { PageActions } from '@/components/layout/HeaderSlot';
import { ApiErrorWrapper } from '@/shared/api/client';
import { SlackMark } from './Artwork';
import { Sidebar } from './Sidebar';
import { Panels, type Modal } from './Panels';
import { Reader } from './Reader';
import {
  boardKey,
  confirmCopy,
  CopyFailure,
  loadBoard,
  loadItem,
  tabNames,
  updateItem,
  type Draft,
  type Format,
  type ReviewBoard,
  type ReviewItem,
  type ReviewOp,
  type Tab,
} from './api';
import './review.css';
import './editor.css';

const detailKey = (id: string, version: string) => ['review-detail', id, version];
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
  const board = useQuery({
    queryKey: boardKey,
    queryFn: ({ signal }) => loadBoard(signal),
    retry: false,
    staleTime: 0,
    refetchInterval: (q) => (q.state.data?.items.some((i) => i.revising) ? 3500 : 12000),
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
          <Link className="linkbtn" to="/workbench?classic=1">
            打开原工作台
            <ArrowRight />
          </Link>
        </div>
      </div>
    );
  return <Workspace board={board.data} fetching={board.isFetching} failed={board.isError} />;
}

type Selection = { tab: Tab; id?: string };
type Editing = { original: ReviewItem; draft: Draft };

function Workspace({ board, fetching, failed }: { board: ReviewBoard; fetching: boolean; failed: boolean }) {
  const client = useQueryClient();
  const { items, sync, enabled } = board;
  const [selection, select] = useState<Selection>(() => {
    const tab =
      (['ready', 'check', 'working', 'done'] as const).find((t) => items.some((i) => i.state === t)) ??
      'ready';
    return { tab, id: items.find((i) => i.state === tab)?.id };
  });
  const [modal, show] = useState<Modal | null>(null);
  const [mobileList, showList] = useState(false);
  const [editing, edit] = useState<Editing | null>(null);
  const [busy, wait] = useState(false);
  const [include, setInclude] = usePreference('leaf.review.includeTitle', false);
  const [autoNext, setAutoNext] = usePreference('leaf.review.autoNext', true);
  const format = include ? 'both' : 'body';
  const lock = useRef(false);
  const current = items.find((i) => i.id === selection.id);
  const tab = current?.state ?? selection.tab;
  const rows = items.filter((i) => i.state === tab);
  const selected = current ?? rows[0];
  const detail = useQuery({
    queryKey: detailKey(selected?.id ?? '', selected?.version ?? ''),
    enabled: !!selected && !editing,
    queryFn: ({ signal }) => loadItem(selected!.id, signal),
    refetchInterval: (q) => (q.state.data?.revising ? 3500 : 12000),
    retry: false,
    staleTime: 10000,
    gcTime: 60000,
  });
  const item =
    editing?.original ??
    (detail.data && {
      ...detail.data,
      editor: detail.data.editor ?? (selected?.version === detail.data.version ? selected.editor : undefined),
    });
  const conflict =
    !!editing && (editing.original.version !== selected?.version || editing.original.id !== selected?.id);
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
  const unsynced = failed || !enabled || !sync.last_sync || !!sync.error || !!sync.gaps || filling;
  const refresh = () => {
    void client.invalidateQueries({ queryKey: boardKey });
    if (selected) void client.invalidateQueries({ queryKey: ['review-detail', selected.id] });
  };
  const leaveEdit = () => {
    if (dirty && !discard()) return false;
    edit(null);
    return true;
  };
  const choose = (t: Tab, id?: string) => {
    if (lock.current || !leaveEdit()) return;
    select({ tab: t, id: id ?? items.find((x) => x.state === t)?.id });
    showList(!id && !!window.matchMedia?.('(max-width: 830px)').matches);
  };
  const next =
    rows.length > 1 ? rows[(rows.findIndex((i) => i.id === selected?.id) + 1) % rows.length] : null;
  function skip() {
    const dest = next ?? items.find((i) => i.state === 'ready') ?? items.find((i) => i.state === 'done');
    if (dest) choose(dest.state, dest.id);
    else {
      showList(true);
      toast('已保留，稍后再核对');
    }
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
    if (op === 'restore' && !window.confirm('恢复自动译稿会替换当前手动修改，确认恢复？')) return;
    if (op === 'adopt' && !window.confirm('确认用新建议稿替换当前版本？')) return;
    void run(async () => {
      const updated = await updateItem(target, op, draft);
      await store(updated);
      edit(null);
      showList(false);
      if (op === 'ignore') select({ tab: 'check', id: next?.id });
      else select({ tab: updated.state, id: updated.id });
      if (op === 'rewrite') return; // The in-place status tracks the job, including early failures.
      toast.success(
        {
          edit: '修改已保存',
          reopen: '已重新放回待审核，剪贴板内容不变',
          ignore: '已收起',
          resolve: '已核对',
          retry: '已请求补做',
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
  function copy(f: Format) {
    if (
      !item ||
      editing ||
      item.blocked ||
      item.revising ||
      item.revision ||
      item.hasRevision ||
      !['ready', 'done'].includes(item.state) ||
      !item.body
    )
      return;
    void run(async () => {
      const updated = await confirmCopy(item, f);
      if (f === 'title') {
        toast.success('已单独复制标题，审核状态未改变');
        return;
      }
      if (item.state === 'done') {
        toast.success('已再次复制');
        return;
      }
      await store(updated);
      if (autoNext) {
        const dest = next ?? items.find((i) => i.state === 'check');
        select(dest ? { tab: dest.state, id: dest.id } : { tab: 'ready' });
      } else select({ tab: updated.state, id: updated.id });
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
      if (
        e.isComposing ||
        e.repeat ||
        modal ||
        mobileList ||
        busy ||
        document.querySelector('[role="dialog"],dialog[open]')
      )
        return;
      if (
        (e.metaKey || e.ctrlKey) &&
        e.key === 'Enter' &&
        !(e.target instanceof HTMLInputElement && !editing)
      ) {
        e.preventDefault();
        if (editing) save();
        else copy(format);
      }
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  });
  const other = (['ready', 'check', 'working', 'done', 'ignored'] as const).find(
    (k) => k !== tab && items.some((i) => i.state === k),
  );
  return (
    <div className="review-desk workspace">
      <PageActions>
        <div className="review-desk top-actions">
          <button
            className="toplink"
            aria-label="Slack 同步范围"
            title="Slack 同步范围"
            onClick={() => show({ type: 'scope' })}
          >
            <SlackMark />
            <b>
              {!enabled ? '连接 Slack' : filling ? 'Slack 补齐中' : unsynced ? '检查同步' : 'Slack 已同步'}
            </b>
            {filling && !failed && !sync.error ? (
              <Clock3 />
            ) : unsynced ? (
              <CircleAlert className="amber" />
            ) : (
              <i className="dot" />
            )}
          </button>
          <button
            className="toplink"
            aria-label="自动化流程"
            title="自动化流程"
            onClick={() => show({ type: 'flow' })}
          >
            <Workflow />
            <b>自动化流程</b>
          </button>
          <Link className="toplink" aria-label="原工作台" title="原工作台" to="/workbench?classic=1">
            <ListChecks />
            <b>原工作台</b>
          </Link>
        </div>
      </PageActions>
      {failed && (
        <div role="alert" className="warning">
          列表暂时无法刷新，正在显示上次的结果。
          <button className="linkbtn" onClick={refresh}>
            重试
          </button>
        </div>
      )}
      <div className={'dashboard ' + (mobileList ? 'showList' : '')}>
        <Sidebar
          board={board}
          tab={tab}
          selected={selected?.id}
          choose={choose}
          close={() => showList(false)}
          busy={busy}
          fetching={fetching}
          scope={() => show({ type: 'scope' })}
          refresh={refresh}
        />
        <section className="main">
          <div className="mobile mbar">
            <button className="linkbtn" onClick={() => showList(true)}>
              <ChevronLeft />
              译文列表 · {rows.length}
            </button>
            <small>
              {tabNames[tab]} · {rows.findIndex((i) => i.id === selected?.id) + 1} / {rows.length}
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
              <h2>
                {!enabled
                  ? '连接 Slack 开始翻译'
                  : tab === 'ready'
                    ? '暂无待审核的译文'
                    : '暂无' + tabNames[tab] + '的译文'}
              </h2>
              {!enabled ? (
                <Link className="primary" to="/slack">
                  前往 Slack
                  <ArrowRight />
                </Link>
              ) : unsynced ? (
                <button className="sub" onClick={() => show({ type: 'scope' })}>
                  检查同步情况
                </button>
              ) : (
                <p>准备好的译文会自动出现在这里。</p>
              )}
              {other && (
                <button
                  className="sub"
                  onClick={() => choose(other, items.find((i) => i.state === other)?.id)}
                >
                  查看{tabNames[other]}
                  <ArrowRight />
                </button>
              )}
            </div>
          )}
        </section>
      </div>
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
