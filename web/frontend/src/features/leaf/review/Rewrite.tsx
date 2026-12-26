import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, Check, ChevronRight, LoaderCircle, RotateCcw, Sparkles, X } from 'lucide-react';
import { changes } from './changes';
import type { Draft, ReviewItem, ReviewOp } from './api';

const prompts = [
  ['更简练', '精简译文，保留所有事实、数字和限定条件。'],
  ['自然些', '让中文读起来更自然，避免生硬的直译。'],
  ['保留原文语气', '贴近原文的措辞和语气，保持原意与情感强度。'],
];

interface RewriteProps {
  item: ReviewItem;
  busy: boolean;
  act: (op: ReviewOp) => void;
  rewrite: (instruction: string) => void;
}
export function Rewrite({ item, busy, act, rewrite }: RewriteProps) {
  const [request, set] = useState(item.revisionError ? item.revisionRequest || '' : '');
  const input = useRef<HTMLInputElement>(null);
  function submit(instruction: string) {
    if (!busy && instruction.trim() && instruction.length <= 600) {
      input.current?.blur();
      rewrite(instruction.trim());
    }
  }
  return (
    <div className="rewrite">
      {item.revisionError && (
        <div className="rewrite-error" role="alert">
          <span>{item.revisionError}</span>
          <button disabled={busy || !request.trim()} onClick={() => submit(request)}>
            重试
          </button>
        </div>
      )}
      <div className="rewrite-entry">
        <Sparkles aria-hidden="true" />
        <input
          ref={input}
          type="text"
          aria-label="改稿要求"
          placeholder="告诉 Leaf 哪里需要改…"
          maxLength={600}
          disabled={busy}
          value={request}
          onChange={(e) => set(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (e.key === 'Enter') {
              e.preventDefault();
              submit(request);
            }
            if (e.key === 'Escape') e.currentTarget.blur();
          }}
        />
        {!request.trim() && (
          <div className="shortcuts">
            {prompts.map(([label, instruction]) => (
              <button
                key={label}
                title={instruction}
                disabled={busy}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => submit(instruction)}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        {request.trim() && (
          <button
            className="send-rewrite"
            aria-label="提交改稿要求"
            title="提交改稿要求"
            onClick={() => submit(request)}
            disabled={busy}
          >
            <ArrowUp />
          </button>
        )}
        {!request && item.canUndoRevision && (
          <button className="undo-rewrite" disabled={busy} onClick={() => act('undo_revision')}>
            <RotateCcw />
            撤销改稿
          </button>
        )}
      </div>
    </div>
  );
}

export function Difference({ from, to }: { from: string; to: string }) {
  const diff = useMemo(() => changes(from, to), [from, to]);
  return (
    <>
      {diff.map(({ type, text }, i) =>
        type === 'insert' ? <ins key={i}>{text}</ins> : type === 'delete' ? <del key={i}>{text}</del> : text,
      )}
    </>
  );
}

export function RewritePreview({ item, version }: { item: ReviewItem; version: Draft }) {
  const [view, select] = useState<'diff' | 'after' | 'before'>('diff');
  const section = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const first = section.current?.querySelector('ins,del');
    const bottom = section.current?.closest('.read')?.getBoundingClientRect().bottom;
    if (view === 'diff' && first && bottom && first.getBoundingClientRect().top > bottom - 50)
      first.scrollIntoView?.({ block: 'center' });
  }, [view, item.version]);
  const show = (field: keyof Draft) =>
    view === 'diff' ? (
      <Difference from={item[field]} to={version[field]} />
    ) : view === 'before' ? (
      item[field]
    ) : (
      version[field]
    );
  const note = item.revision?.note || item.revisionNote;
  return (
    <div className="revision" ref={section}>
      <div className="detailnav">
        {(
          [
            ['diff', '改动对照'],
            ['after', '建议稿'],
            ['before', '当前稿'],
          ] as const
        ).map(([key, title]) => (
          <button
            key={key}
            className={view === key ? 'tab on' : 'tab'}
            aria-pressed={view === key}
            onClick={() => select(key)}
          >
            {title}
          </button>
        ))}
      </div>
      {note && (
        <div className="revision-note">
          <Sparkles />
          {note}
        </div>
      )}
      {item.revision?.warnings?.length ? (
        <div role="alert" className="warning">
          {item.revision.warnings.join(' ')}
        </div>
      ) : null}
      <div className="story">
        <div className="headline">
          <h2>{show('title')}</h2>
        </div>
        <div className="prose">{show('body')}</div>
      </div>
    </div>
  );
}

export function RewriteActions({
  item,
  act,
  busy,
  skip,
  hasNext,
}: Pick<RewriteProps, 'item' | 'act' | 'busy'> & { skip: () => void; hasNext: boolean }) {
  if (item.revising)
    return (
      <div className="actions between">
        <span className="revising" role="status">
          <LoaderCircle />
          正在改稿…
        </span>
        <div className="row">
          <button disabled={busy} className="navbtn" onClick={() => act('dismiss_revision')}>
            <X />
            取消改稿
          </button>
          {hasNext && (
            <button disabled={busy} className="sub" onClick={skip}>
              先看下一篇
              <ChevronRight />
            </button>
          )}
        </div>
      </div>
    );
  return (
    <div className="actions between">
      <small className="footnote">当前稿未变动</small>
      <div className="row">
        <button
          disabled={busy}
          className="sub"
          onClick={() => act(item.revision ? 'dismiss_revision' : 'resolve')}
        >
          保留当前稿
        </button>
        <button
          disabled={busy}
          className="primary"
          onClick={() => act(item.revision ? 'accept_revision' : 'adopt')}
        >
          <Check />
          {item.revision ? '采用改稿' : '采用新建议稿'}
        </button>
      </div>
    </div>
  );
}
