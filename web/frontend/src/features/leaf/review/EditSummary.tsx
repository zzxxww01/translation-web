import { useState } from 'react';
import { ChevronDown, MessageSquareQuote, Feather } from 'lucide-react';
import type { ReviewItem } from './api';

export function EditSummary({ item, source }: { item: ReviewItem; source: (index?: number) => void }) {
  const [expanded, show] = useState(false);
  const { editor, thread } = item;
  const summary = editor?.summary?.trim() || item.reason;
  const focus = item.blocked
    ? '原讨论有暂停要求或尚未核实，请先查看原讨论。'
    : item.failed
      ? item.progress || item.warnings[0] || '自动处理未完成，可以补做或手动修改。'
      : editor?.focus ||
        item.warnings[0] ||
        (item.state === 'check' ? item.progress || '请核对原讨论和译稿。' : '');
  const references = Array.from(new Set(editor?.evidence ?? [])).filter((index) => !!thread[index]);
  const more = Array.from(new Set([...(editor?.findings ?? []), ...item.warnings])).filter(
    (note) => note && note !== focus && note !== summary,
  );
  if (!summary && !focus && !more.length) return null;
  return (
    <div className={'editor-note' + (focus ? ' needs-input' : '')}>
      <Feather className="note-mark" aria-hidden="true" />
      <div className="note-copy">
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
