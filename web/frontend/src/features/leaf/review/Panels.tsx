import { useEffect, useRef, type ReactNode } from 'react';
import { DeskLink as Link } from '@/components/layout/DeskLinks';
import { ArrowUpRight, Check, RefreshCw, Search, Workflow, X } from 'lucide-react';
import { SlackMark } from './Artwork';
import { groupOf, groups, titles } from './taskGroups';
import type { ReviewBoard, ReviewItem } from './api';

function Panel({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    node.querySelector('textarea')?.select();
    node.querySelector('.cited')?.scrollIntoView?.({ block: 'center' });
    return () => node.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          const { left, right, top, bottom } = e.currentTarget.getBoundingClientRect();
          if (e.clientX < left || e.clientX > right || e.clientY < top || e.clientY > bottom) close();
        }
      }}
    >
      <div className="between modalhead">
        <h2>{title}</h2>
        <button className="icon" aria-label="关闭" onClick={close}>
          <X />
        </button>
      </div>
      <div className="modalin">{children}</div>
    </dialog>
  );
}

function stamp(t: number) {
  return t
    ? new Date(t * 1000).toLocaleString('zh-CN', {
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '暂无记录';
}

export type Modal =
  | { type: 'scope' | 'flow' }
  | { type: 'source'; item: ReviewItem; index?: number }
  | { type: 'copy'; text: string };

interface Props {
  modal: Modal;
  board: ReviewBoard;
  show: (modal: Modal | null) => void;
  autoNext: boolean;
  setAutoNext: (v: boolean) => void;
  refresh: () => void;
  fetching: boolean;
}

export function Panels({ modal, board, show, autoNext, setAutoNext, refresh, fetching }: Props) {
  const close = () => show(null);
  const { sync, enabled, items } = board;
  if (modal.type === 'copy')
    return (
      <Panel title="请手动复制" close={close}>
        <p>浏览器没有允许写入剪贴板，审核状态未改变。可选中下方文字手动复制。</p>
        <textarea readOnly aria-label="待复制文字" className="manual-copy" value={modal.text} />
        <div className="right">
          <button className="sub" onClick={close}>
            返回译文
          </button>
        </div>
      </Panel>
    );
  if (modal.type === 'source') {
    const { item } = modal;
    return (
      <Panel title="Slack 原讨论" close={close}>
        <div className="between wrap">
          <div className="row meta">
            <SlackMark /> {item.channel ? '# ' + item.channel : 'Slack'}
          </div>
          {item.slack_url?.startsWith('/slack?') && (
            <Link className="linkbtn" to={item.slack_url}>
              打开完整讨论
              <ArrowUpRight />
            </Link>
          )}
        </div>
        {item.thread.map((msg, i) => (
          <div key={i} className={i === modal.index ? 'msg cited' : 'msg'}>
            <span className="avatar">{msg.who?.slice(0, 1) || 'S'}</span>
            <div>
              <div className="row wrap">
                <b>{msg.who}</b>
                <small>{stamp(msg.time)}</small>
                {i === modal.index && <span className="badge">摘要依据</span>}
              </div>
              <p>{msg.text}</p>
            </div>
          </div>
        ))}
        {!item.thread.length && <div className="notice">暂时没有可展示的讨论记录。</div>}
        {item.source && (
          <>
            <h3>待译原文</h3>
            <div className="english">
              <p>{item.source}</p>
            </div>
          </>
        )}
        <div className="right">
          <button className="sub" onClick={close}>
            回到译文
          </button>
        </div>
      </Panel>
    );
  }
  if (modal.type === 'scope')
    return (
      <Panel title="同步与审核设置" close={close}>
        <div className="between wrap">
          <h3>Slack 读取范围</h3>
          <button className="linkbtn" onClick={() => show({ type: 'flow' })}>
            <Workflow /> 自动化流程
          </button>
        </div>
        <div className="row meta">
          <SlackMark />
          {enabled ? '最近检查新消息 · ' + stamp(sync.recent_sync ?? sync.last_sync) : '尚未连接 Slack'}
        </div>
        {!enabled && <div className="notice">请先到 Slack 页面连接账号。</div>}
        {enabled && (
          <>
            <div className="metrics">
              <div>
                <b>{sync.conversations}</b>个会话
              </div>
              <div>
                <b>{sync.threads}</b>条讨论
              </div>
              <div>
                <b>{sync.gaps}</b>处同步缺口
              </div>
            </div>
            <div className="detailsList">
              {sync.recent_sync !== undefined && (
                <div>
                  <b>最近补齐历史</b>
                  <span>{stamp(sync.last_sync)}</span>
                </div>
              )}
              <div>
                <b>历史消息完整</b>
                <span>
                  {sync.history_complete} / {sync.conversations} 个会话
                </span>
              </div>
              <div>
                <b>回复完整</b>
                <span>
                  {sync.threads_complete} / {sync.threads} 条讨论
                </span>
              </div>
              {!!sync.legacy_pending && (
                <div>
                  <b>待核验旧会话</b>
                  <span>{sync.legacy_pending} 个</span>
                </div>
              )}
              {!!sync.legacy_unavailable && (
                <div>
                  <b>无权或无法确认的旧会话</b>
                  <span>{sync.legacy_unavailable} 个</span>
                </div>
              )}
            </div>
            {!!sync.gaps && <p className="warning">部分消息或回复尚未取全，列表可能不完整。</p>}
            {sync.error && <p className="warning">{sync.error}</p>}
            {sync.error && sync.retry_after > 0 && (
              <p className="muted">下次重试 · {sync.retry_after} 秒后</p>
            )}
          </>
        )}
        {!board.workspace && <label className="choiceSwitch">
          <input type="checkbox" checked={autoNext} onChange={(e) => setAutoNext(e.target.checked)} />
          复制成功后自动打开下一篇
        </label>}
        <div className="between end wrap">
          <Link to="/slack" className="linkbtn">
            前往 Slack <ArrowUpRight />
          </Link>
          <button disabled={fetching} className="sub" onClick={refresh}>
            <RefreshCw />
            刷新状态
          </button>
        </div>
      </Panel>
    );
  return (
    <Panel title="自动化流程" close={close}>
      <div className="notice">
        {groups
          .map((key) => ({ label: titles[key], count: items.filter((i) => groupOf(i) === key).length }))
          .filter((i) => i.count)
          .map((i) => i.label + ' ' + i.count + ' 篇')
          .join(' · ') || '暂无翻译任务'}
      </div>
      <div className="steps">
        {[
          ['读取 Slack 讨论', '根据已同步的原帖、回复和翻译要求识别任务。'],
          ['翻译与润色', '在「润色记录」中查看已完成的步骤，手动修改后保留你的版本。'],
          ['自动校对', '对照原文和讨论复核数字、链接和更正，自动修正有明确依据的差异。'],
          ['需要你决定', '遇到依据冲突或意图不明时，可以保留当前稿，也可以让 AI 按你的选择改稿。'],
          ['审核并复制', '默认只复制正文，也可选择标题和正文。已复制的译文可以再次复制或重新审核。'],
        ].map(([name, body], i) => (
          <div key={name} className="step">
            <i>{i + 1}</i>
            <div>
              <b>{name}</b>
              <p>{body}</p>
            </div>
          </div>
        ))}
      </div>
      <div className="between end">
        <button className="linkbtn" onClick={() => show({ type: 'scope' })}>
          <Search />
          同步与审核设置
        </button>
        <button className="sub" onClick={close}>
          <Check />
          关闭流程
        </button>
      </div>
    </Panel>
  );
}
