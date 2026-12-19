import * as Dialog from '@radix-ui/react-dialog';
import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { apiClient } from '@/shared/api/client';
import type { Subject, DeliveryMap, RecordEntry } from './api';
import { recordFor, stepNames } from './workflow';

const actions = {
  submit: '提交审核',
  approve: '审核通过',
  return: '退回修改',
  deliver: '确认已交付',
  reopen: '撤销交付，重新审核',
};
type Action = keyof typeof actions;
const options: Record<keyof typeof stepNames, Action[]> = {
  draft: ['submit'],
  review: ['approve', 'return'],
  ready: ['deliver', 'return'],
  returned: ['submit'],
  delivered: ['reopen'],
};
const date = (at: number) => new Date(1000 * at).toLocaleString('zh-CN', { hour12: false });

export function Delivery({
  subject,
  entries,
  title,
  blocked = false,
  compact = false,
}: {
  subject: Subject;
  entries?: DeliveryMap;
  title: string;
  blocked?: boolean;
  compact?: boolean;
}) {
  const [open, show] = useState(false);
  const [note, write] = useState('');
  const [busy, wait] = useState(false);
  const [error, report] = useState('');
  const [seen, remember] = useState('');
  const client = useQueryClient();
  const { entry, state, changed } = recordFor(subject, entries);
  const token = subject.version + ':' + (entry?.seq ?? 0);
  const outdated = seen !== token;
  const label = changed ? '稿件已改' : state === 'draft' ? '送审' : stepNames[state];
  function toggle(v: boolean) {
    if (busy) return;
    remember(token);
    report('');
    write('');
    show(v);
  }
  async function save(action: Action) {
    if (outdated || busy) return;
    if (action === 'return' && !note.trim()) {
      report('请填写退回原因');
      return;
    }
    wait(true);
    report('');
    try {
      const updated = await apiClient.post<RecordEntry>(
        '/leaf/delivery',
        { ...subject, title: title.slice(0, 500), seq: entry?.seq ?? 0, action, note: note.trim() },
        { retry: false },
      );
      await client.invalidateQueries({ queryKey: ['leaf'] });
      show(false);
      toast.success('已记录 · ' + stepNames[updated.stage]);
    } catch (e) {
      report(e instanceof Error ? e.message : '保存失败，请刷新后重试');
      void client.invalidateQueries({ queryKey: ['leaf'] });
      void client.invalidateQueries({ queryKey: ['articles', 'projects'] });
      void client.invalidateQueries({ queryKey: ['post-drafts'] });
    } finally {
      wait(false);
    }
  }
  return (
    <Dialog.Root open={open} onOpenChange={toggle}>
      <Dialog.Trigger asChild>
        <button
          className={compact ? 'quick-delivery' : 'delivery-link'}
          title="审核与交付"
          aria-label={label + ' · ' + title}
          data-delivery={state}
        >
          {compact ? '审核与交付' : label + ' ›'}
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="leaf-shade" />
        <Dialog.Content className="leaf leaf-dialog handoff">
          <div className="line picker-head">
            <Dialog.Title>审核与交付</Dialog.Title>
            <Dialog.Close disabled={busy}>关闭</Dialog.Close>
          </div>
          <h3>{title}</h3>
          <Dialog.Description>仅登记当前版本。请在实际交付后确认，不会自动发送或发布。</Dialog.Description>
          <div className="review-path">
            {(['review', 'ready', 'delivered'] as const).map((k) => (
              <span key={k} aria-current={state === k ? 'step' : undefined}>
                {stepNames[k]}
              </span>
            ))}
          </div>
          {changed && <p role="alert">原稿已修改，需重新提交审核。旧记录保留在下方。</p>}
          {blocked && <p role="alert">请先核对原帖中的暂停或更正提醒，再通过审核或确认交付。</p>}
          {state === 'returned' && <p role="alert">退回原因 · {entry?.note}</p>}
          <label>
            备注或交付去向
            <textarea
              value={note}
              disabled={busy}
              onChange={(e) => write(e.target.value)}
              maxLength={500}
              placeholder="可选，退回时请填写修改原因"
            />
          </label>
          {outdated ? (
            <p role="alert">记录已变化，请关闭后重新核对。</p>
          ) : (
            error && <p role="alert">{error}</p>
          )}
          <div className="buttons">
            {options[state].map((x) => (
              <button
                key={x}
                className={x === 'return' || x === 'reopen' ? '' : 'primary'}
                disabled={outdated || busy || (blocked && ['approve', 'deliver'].includes(x))}
                onClick={() => void save(x)}
              >
                {actions[x]}
              </button>
            ))}
          </div>
          {entry && (
            <div className="handoff-log">
              <h3>操作记录</h3>
              {[...entry.events].reverse().map((e, i) => (
                <div key={i}>
                  <small>
                    {date(e.at)} {e.version !== subject.version ? ' · 旧版' : ''}
                  </small>
                  <div>
                    {actions[e.action as Action]} {e.note}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function DeliveryHistory({ entries, media }: { entries?: DeliveryMap; media: boolean }) {
  const list = Object.entries(entries ?? {})
    .filter(([, entry]) => !media || entry.kind === 'job')
    .sort((a, b) => b[1].at - a[1].at);
  if (!list.length) return null;
  return (
    <Dialog.Root>
      <Dialog.Trigger className="history-link">审核与交付记录 · {list.length} ↗</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="leaf-shade" />
        <Dialog.Content className="leaf leaf-dialog handoff">
          <div className="line picker-head">
            <Dialog.Title>审核与交付记录</Dialog.Title>
            <Dialog.Close>关闭</Dialog.Close>
          </div>
          <Dialog.Description>
            按最近操作排序，包含旧版与已归档稿件。当前状态以工作台清单为准。
          </Dialog.Description>
          {list.map(([key, entry]) => (
            <details className="history-item" key={key}>
              <summary>
                {entry.title || key} · {stepNames[entry.stage]}
              </summary>
              <div className="handoff-log">
                {[...entry.events].reverse().map((e, i) => (
                  <div key={i}>
                    <small>
                      {date(e.at)} · 版本 {e.version.slice(0, 8)}
                    </small>
                    <div>
                      {actions[e.action as Action]} {e.note}
                    </div>
                  </div>
                ))}
              </div>
            </details>
          ))}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
