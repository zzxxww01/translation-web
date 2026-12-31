import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { DeskLink as Link } from '@/components/layout/DeskLinks';
import { ChevronDown, MessageSquareQuote, Feather } from 'lucide-react';
import { list } from '../api';
import type { ReviewItem } from './api';
import { proofBrief } from './taskGroups';

interface Props {
  item: ReviewItem;
  source: (index?: number) => void;
  busy: boolean;
  rewrite?: (instruction: string) => void;
  disposition?: (op: 'ignore' | 'resolve') => void;
}

function HeldProjects({ url }: { url: string }) {
  const params = new URLSearchParams(url.split('?')[1]);
  const channel = params.get('tc');
  const thread = params.get('t');
  const board = useQuery({ queryKey: ['leaf'], queryFn: list, enabled: !!channel && !!thread });
  const held = Object.values(board.data?.projects ?? {}).filter(
    (p) => p.hold && p.threads.some(([c, t]) => c === channel && t === thread),
  );
  return held.map((p) => (
    <div key={p.id}>
      <Link className="linkbtn max-w-full" to={'/workbench?p=' + encodeURIComponent(p.id)}>
        查看暂停项目 · <span className="truncate" title={p.title}>{p.title}</span>
      </Link>
    </div>
  ));
}

export function EditSummary({ item, source, busy, rewrite, disposition }: Props) {
  const [expanded, show] = useState(false);
  const { editor, thread } = item;
  const proof = !item.blocked && item.state !== 'ignored' ? item.proof : null;
  const deciding = proof?.status === 'decision' && item.state !== 'done';
  const brief = proof && proofBrief(item);
  const summary = proof
    ? brief?.summary || proof.note || (proof.status === 'verified' ? '校对完成' : '')
    : editor?.summary?.trim() || item.reason;
  const focus = item.blocked
    ? '请先核对原讨论的最新要求。'
    : proof
      ? deciding
        ? proof.question || editor?.focus
        : ''
      : item.failed
        ? item.progress || item.warnings[0] || '自动处理未完成，可以补做或手动修改。'
        : editor?.focus ||
          item.warnings[0] ||
          (item.state === 'check' ? item.progress || '请核对原讨论和译稿。' : '');
  const references = Array.from(new Set(editor?.evidence ?? [])).filter((index) => !!thread[index]);
  const more = Array.from(
    new Set(
      proof
        ? [editor?.summary.trim(), proof.note, ...(proof.changes ?? [])]
        : [...(editor?.findings ?? []), ...item.warnings],
    ),
  ).filter((note) => note && note !== focus && note !== summary);
  if (!summary && !focus && !more.length) return null;
  return (
    <div className={'editor-note' + (focus ? ' needs-input' : '')}>
      <Feather className="note-mark" aria-hidden="true" />
      <div className="note-copy">
        {proof && (
          <strong className="proof-label">
            {brief?.label ||
              (proof.status === 'decision' ? '待决定' : proof.status === 'error' ? '校对未完成' : '自动校对')}
          </strong>
        )}
        {summary && <span>{summary}</span>}
        {references.map((index, n) => (
          <button
            key={index}
            className="evidence"
            aria-label={'查看依据 · ' + thread[index].who + ' · 第 ' + (index + 1) + ' 条消息'}
            title={thread[index].who + ' · ' + thread[index].text.slice(0, 100)}
            onClick={() => source(index)}
          >
            <MessageSquareQuote />
            {references.length > 1 ? n + 1 : '依据'}
          </button>
        ))}
        {more.length > 0 && (
          <button className="why" aria-expanded={expanded} onClick={() => show(!expanded)}>
            {expanded ? '收起' : '细节'}
            <ChevronDown />
          </button>
        )}
        {focus && (
          <p role="status" className="editor-focus">
            {focus}
          </p>
        )}
        {item.blocked && item.slack_url && <HeldProjects url={item.slack_url} />}
        {deciding && disposition && (
          <>
            <div className="proof-options">
              <button disabled={busy} onClick={() => disposition('ignore')}>
                从待办收起
              </button>
              <button disabled={busy} onClick={() => disposition('resolve')}>
                保留稿件，进入审核
              </button>
            </div>
            <small>只更新工作台，不更改 Slack，也不会自动复制。</small>
          </>
        )}
        {deciding && !disposition && !!proof.options?.length && !item.revising && !item.hasRevision && (
          <div className="proof-options">
            {proof.options.map((choice, i) => {
              const instruction =
                '按我的选择调整译稿。' + (focus || '') + ' 我的选择是「' + choice + '」。其他内容不变。';
              return rewrite && instruction.length <= 600 ? (
                <button key={i} disabled={busy} onClick={() => rewrite(instruction)}>
                  <span>{choice}</span>
                  <b>按此改稿</b>
                </button>
              ) : (
                <span key={i}>{choice}</span>
              );
            })}
          </div>
        )}
        {expanded && (
          <ul>
            {more.map((note, i) => (
              <li key={i}>{note}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
