import { useState } from 'react';
import {
  AlignLeft,
  ArrowUpRight,
  Check,
  CheckCheck,
  ChevronDown,
  CircleAlert,
  CircleCheck,
  Clock3,
  Copy,
  PenLine,
  RotateCcw,
  Undo2,
  X,
} from 'lucide-react';
import { groupOf, titles, taskType, sourceName, workFor } from './taskGroups';
import { SlackMark } from './Artwork';
import { EditSummary } from './EditSummary';
import { Materials } from './QuickReview';
import { CopyDestination } from './CopyDestination';
import { Difference, Rewrite, RewriteActions, RewritePreview } from './Rewrite';
import {
  canCopyDraft,
  copyText,
  displayTime,
  type Draft,
  type Format,
  type ReviewItem,
  type ReviewOp,
} from './api';

const views = { final: '译文', compare: '中英对照', stages: '润色记录' };
const paragraphs = (s: string) => s.trim().split(/\r?\n\s*\r?\n/);
function Comparison({ item }: { item: ReviewItem }) {
  if (!item.source) return <div className="notice">没有可对照的原文，请查看原讨论。</div>;
  const originals = paragraphs(item.source),
    translations = paragraphs(item.body);
  const pairs =
    originals.length === translations.length
      ? originals.map((v, i) => [v, translations[i]])
      : [[item.source, item.body]];
  return (
    <div className="story compare">
      <div className="pair labels">
        <b>英文原文</b>
        <b>中文译文</b>
      </div>
      {pairs.map(([en, zh], i) => (
        <div className="pair" key={i}>
          <p lang="en">{en}</p>
          <p>{zh}</p>
        </div>
      ))}
    </div>
  );
}

function History({ item, busy, act }: Pick<Props, 'item' | 'busy' | 'act'>) {
  const labels = ['初译', '可读性优化', '地道表达', '更连贯'];
  const stages = item.stages.map((text, i) => [labels[i] || '修订稿', text]);
  const snapshot = item.beforeProof;
  if (snapshot) {
    stages.push(['校对前稿件', snapshot.title + '\n\n' + snapshot.body]);
    stages.push(['当前稿件', item.title + '\n\n' + item.body]);
  } else if (item.canUndoRevision) stages.push(['已采用的改稿', item.body]);
  else if (item.manual) stages.push(['手动修订', item.body]);
  return (
    <div className="story steps">
      <div className="between wrap">
        <h3>译稿版本</h3>
        <small>复制始终使用当前终稿</small>
      </div>
      {item.proof && item.proof.status !== 'pending' && (
        <section className="proof-history">
          <b>自动校对</b>
          <p>{item.proof.note}</p>
          {item.proof.changes?.map((change, i) => (
            <p key={i}>{change}</p>
          ))}
          {snapshot && (snapshot.body !== item.body || snapshot.title !== item.title) && (
            <details className="revision">
              <summary>对照校对前后</summary>
              {snapshot.title !== item.title && (
                <p>
                  <Difference from={snapshot.title} to={item.title} />
                </p>
              )}
              {snapshot.body !== item.body && (
                <p>
                  <Difference from={snapshot.body} to={item.body} />
                </p>
              )}
            </details>
          )}
          {snapshot &&
            item.proof.canUndo &&
            !item.revising &&
            !item.blocked &&
            ['ready', 'check'].includes(item.state) && (
              <button disabled={busy} className="sub" onClick={() => act('undo_proof')}>
                <Undo2 />
                还原校对前稿件
              </button>
            )}
        </section>
      )}
      {stages.length === 0 && <p className="muted">暂无可查看的历史版本。</p>}
      {stages.map(([name, text], i) => {
        const [first, ...rest] = paragraphs(text);
        return (
          <div key={name} className="step">
            <i>{i + 1}</i>
            <div>
              <b>{name}</b>
              <p>{first}</p>
              {rest.length > 0 && (
                <details>
                  <summary className="linkbtn">其余 {rest.length} 段</summary>
                  {rest.map((v, i) => (
                    <p key={i}>{v}</p>
                  ))}
                </details>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

interface Props {
  item: ReviewItem;
  busy: boolean;
  edit: Draft | null;
  setEdit: (draft: Draft | null) => void;
  conflict: boolean;
  cancelEdit: () => void;
  save: () => void;
  source: (index?: number) => void;
  rewrite: (instruction: string) => void;
  format: Format;
  setFormat: (f: Format) => void;
  copy: (f: Format) => void;
  act: (op: ReviewOp) => void;
  skip: () => void;
  hasNext: boolean;
  refresh: () => void;
  autoNext: boolean;
}
export function Reader({
  item,
  busy,
  edit,
  setEdit,
  conflict,
  cancelEdit,
  save,
  source,
  rewrite,
  format,
  setFormat,
  copy,
  act,
  skip,
  hasNext,
  refresh,
  autoNext,
}: Props) {
  const [view, setView] = useState<keyof typeof views>('final');
  const group = groupOf(item);
  const pending = group === 'working' && item.proof?.status === 'pending';
  const proofError = group === 'retry' && item.proof?.status === 'error';
  const proofLocked = pending || proofError;
  const check = !proofLocked && (item.state === 'check' || item.blocked || group === 'check');
  const done = item.state === 'done';
  const canEdit = !proofLocked && !!item.body && ['check', 'ready', 'done'].includes(item.state);
  const canRewrite = canEdit && !done && !item.failed && !item.blocked && !item.suggestion && !!item.source;
  const proposed =
    !proofLocked &&
    !item.failed &&
    !item.blocked &&
    !edit &&
    (item.revision ||
      (check && item.suggestion && item.body ? { title: item.title, body: item.suggestion } : null));
  const canCopy = canCopyDraft(item);
  const canRetry = !item.blocked && (item.state === 'ignored' || (check && (item.failed || !item.body)));
  // A request to withdraw the post is a disposition, never a rewrite instruction.
  const choices = item.proof?.options ?? [];
  const disposition =
    item.proof?.status === 'decision' &&
    item.state === 'check' &&
    canRewrite &&
    !edit &&
    !proposed &&
    !item.revising &&
    choices.length === 2 &&
    choices.some((t) => /^(?:撤稿|撤下|作废|暂不发布|取消发布|收起本条)/.test(t)) &&
    choices.some((t) => /^(?:保留|沿用)(?:当前|现有|原|这|本)/.test(t));
  const status = pending ? '自动校对中' : titles[group];
  const Icon = check || proofError ? CircleAlert : done ? CheckCheck : canCopy ? CircleCheck : Clock3;
  const title = done ? '再次复制' : '确认并复制';
  const afterStory = canCopy && item.proof?.status === 'verified' && view === 'final' && !edit;
  const note = (
    <EditSummary
      item={item}
      source={source}
      busy={busy}
      disposition={disposition ? act : undefined}
      rewrite={canRewrite && !edit && !proposed && !item.revising ? rewrite : undefined}
    />
  );
  return (
    <>
      <div className="read" key={edit ? 'edit' : view}>
        <div className="inner">
          <div className="between wrap">
            <div className="row meta wrap">
              <span className={check || proofError ? 'badge warn' : 'badge'}>
                <Icon />
                {status}
              </span>
              <b>{group === 'ready' ? workFor(item).action : taskType(item)}</b>
              <SlackMark />
              <span className="source">{sourceName(item)}</span>
              {item.who && <span>{item.who}</span>}
              <span>{displayTime(item.updated)}</span>
            </div>
            <button className="linkbtn" onClick={() => source()}>
              查看原讨论
              <ArrowUpRight />
            </button>
          </div>
          {group === 'ready' && <p className="ag-use">{workFor(item).use}</p>}
          {!!item.missingFiles && (
            <button className="linkbtn ag-missing" onClick={() => source()}>
              <CircleAlert /> Slack 有 {item.missingFiles} 个附件不可用，查看原讨论 <ArrowUpRight />
            </button>
          )}
          {!afterStory && note}
          {item.selection && !item.blocked && <div className="row meta wrap">
            {item.priorityLabel && <b>{item.priorityLabel}</b>}
            <b>{item.platform}</b>{item.topic && <span>{item.topic}</span>}
            {!item.missingFiles && <span>{item.selection}</span>}
            {item.requestUrl && <a className="linkbtn" href={item.requestUrl} target="_blank" rel="noreferrer">转发要求 ↗</a>}
            {item.asset && <a className="linkbtn" href={item.assetUrl || '/api/slack-inbox/files/' + encodeURIComponent(item.asset)} target="_blank" rel="noreferrer">
              {item.assetUrl ? '在 Slack 打开指定素材' : '打开指定素材'} ↗
            </a>}
          </div>}
          {!!item.body && !proposed && (
            <div className="detailnav">
              {(Object.keys(views) as (keyof typeof views)[]).map((k) => (
                <button
                  key={k}
                  className={'tab ' + (view === k ? 'on' : '')}
                  aria-pressed={view === k}
                  disabled={!!edit}
                  onClick={() => setView(k)}
                >
                  {views[k]}
                </button>
              ))}
              {edit ? (
                <button className="sub" disabled={busy} onClick={cancelEdit}>
                  <X />
                  取消编辑
                </button>
              ) : (
                canEdit &&
                !item.revising && (
                  <button
                    className="sub"
                    disabled={busy}
                    onClick={() => {
                      setView('final');
                      setEdit({ title: item.title, body: item.body });
                    }}
                  >
                    <PenLine />
                    编辑
                  </button>
                )
              )}
            </div>
          )}
          {proposed ? (
            <RewritePreview item={item} version={proposed} />
          ) : edit ? (
            <div className="editform">
              {conflict && (
                <p className="warning" role="alert">
                  已有更新，你输入的内容仍在下方。请先保留改动，退出编辑后核对最新版本。
                </p>
              )}
              <label>
                标题
                <input
                  aria-label="标题"
                  disabled={busy}
                  value={edit.title}
                  onChange={(e) => setEdit({ ...edit, title: e.target.value })}
                />
              </label>
              <label>
                正文
                <textarea
                  aria-label="正文"
                  disabled={busy}
                  value={edit.body}
                  onChange={(e) => setEdit({ ...edit, body: e.target.value })}
                />
              </label>
              <div className="between wrap">
                <small>空行分段</small>
                {item.manual && item.stages.length > 0 && !item.failed && (
                  <button className="linkbtn" disabled={busy || conflict} onClick={() => act('restore')}>
                    <RotateCcw />
                    恢复自动译稿
                  </button>
                )}
              </div>
            </div>
          ) : (
            <>
              {view === 'compare' ? (
                <Comparison item={item} />
              ) : view === 'stages' ? (
                <History item={item} busy={busy} act={act} />
              ) : (
                <div className="story">
                  <div className="headline">
                    <h2>{item.title}</h2>
                    {canCopy && !!item.title && (
                      <button
                        className="icon"
                        disabled={busy}
                        title="单独复制标题"
                        aria-label="单独复制标题"
                        onClick={() => copy('title')}
                      >
                        <Copy />
                      </button>
                    )}
                  </div>
                  <Materials item={item} />
                  {done && <CopyDestination platform={item.platform} />}
                  {!item.body && !check && <p className="muted">{item.progress || status}</p>}
                  <div className="prose">
                    {paragraphs(item.body || item.source).map((p, i) => (
                      <p key={i}>{p}</p>
                    ))}
                  </div>
                </div>
              )}
              {afterStory && note}
              {view !== 'stages' && (
                <div className="checks">
                  {(item.manual || item.canUndoRevision) && (
                    <span>
                      <PenLine />
                      {item.canUndoRevision ? '已采用改稿' : '手动修改已保存'}
                    </span>
                  )}
                  {item.checks.map((c, i) => (
                    <span key={i}>
                      <Check />
                      {c}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
      <div className="bottom">
        {canRewrite && !edit && !proposed && !item.revising && (
          <Rewrite key={item.version} item={item} act={act} rewrite={rewrite} busy={busy} />
        )}
        {proofLocked ? (
          <div className="actions between">
            <small>{pending ? '校对完成后可审阅终稿' : '系统保留了现有译稿'}</small>
            <div className="row wrap">
              {hasNext && (
                <button className="navbtn" disabled={busy} onClick={skip}>
                  先看下一篇
                </button>
              )}
              {pending ? (
                <button className="sub" onClick={refresh} disabled={busy}>
                  刷新状态
                </button>
              ) : (
                <button className="primary" disabled={busy} onClick={() => act('retry_proof')}>
                  重新校对
                </button>
              )}
            </div>
          </div>
        ) : proposed || (item.revising && !edit) ? (
          <RewriteActions item={item} act={act} busy={busy} skip={skip} hasNext={hasNext} />
        ) : edit ? (
          <div className="actions between">
            <small>修改保存后请重新审核</small>
            <button
              className="primary"
              disabled={busy || conflict || !edit.body.trim() || !edit.title.trim()}
              onClick={save}
            >
              <Check />
              保存修改
            </button>
          </div>
        ) : canCopy ? (
          <div className="actions between">
            <div className="row">
              <label className="option">
                <AlignLeft />
                {format === 'both' ? '标题和正文' : '仅正文'}
                <ChevronDown />
                <select
                  aria-label="复制范围"
                  value={format}
                  disabled={busy}
                  onChange={(e) => setFormat(e.target.value === 'both' ? 'both' : 'body')}
                >
                  <option value="body">仅正文</option>
                  <option value="both">标题和正文</option>
                </select>
              </label>
              <span className="footnote">{copyText(item, format).replace(/\s/g, '').length} 字</span>
              {hasNext && <span className="footnote qv-keys">J / K 切换 · Esc 返回</span>}
            </div>
            <div className="row">
              {done ? (
                <button className="sub" disabled={busy} onClick={() => act('reopen')}>
                  <Undo2 />
                  重新审核
                </button>
              ) : (
                <button className="navbtn" disabled={busy || !hasNext} onClick={skip}>
                  先看下一篇
                </button>
              )}
              {item.completeOnly && !done && (
                <button className="sub" disabled={busy} onClick={() => act('ignore')} title="移到已收起，随时可以恢复">
                  {item.taskType === '内部提醒' ? '收起提醒' : '暂不发'}
                </button>
              )}
              <button
                className="primary"
                aria-label={title}
                disabled={busy}
                onClick={() => copy(format)}
                title={!done && autoNext ? '复制后自动进入下一篇' : title}
              >
                <Copy />
                {title}
                <kbd>Ctrl ↵</kbd>
              </button>
            </div>
          </div>
        ) : (
          <div className="actions between">
            {check && (
              <button className="sub" disabled={busy} onClick={skip}>
                <Clock3 />
                稍后处理
              </button>
            )}
            <div className="row wrap">
              {check && !disposition && item.state !== 'ignored' && (
                <button className="navbtn" disabled={busy} onClick={() => act('ignore')}>
                  收起
                </button>
              )}
              {(item.blocked || item.state === 'working') && (
                <button className="sub" disabled={busy} onClick={refresh}>
                  刷新状态
                </button>
              )}
              {canRetry && (
                <button className="sub" disabled={busy} onClick={() => act('retry')}>
                  {item.shelved ? '恢复原稿' : '手动补做'}
                </button>
              )}
              {check && !disposition && item.body && !item.blocked && !item.failed && (
                <button className="primary" disabled={busy} onClick={() => act('resolve')}>
                  已核对，保留此稿
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </>
  );
}
