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
  Sparkles,
  Undo2,
  X,
} from 'lucide-react';
import { SlackMark } from './Artwork';
import {
  copyText,
  displayTime,
  tabNames,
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

function History({ item }: { item: ReviewItem }) {
  const labels = ['初译', '可读性优化', '地道表达', '更连贯'];
  const stages = item.stages.map((text, i) => [labels[i] || '修订稿', text]);
  if (item.manual) stages.push(['手动修订', item.body]);
  return (
    <div className="story steps">
      <div className="between wrap">
        <h3>译稿版本</h3>
        <small>复制始终使用当前终稿</small>
      </div>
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
  source: () => void;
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
  const check = item.state === 'check' || item.blocked;
  const done = item.state === 'done';
  const canEdit = !!item.body && ['check', 'ready', 'done'].includes(item.state);
  const canCopy = !!item.body && !check && (done || item.state === 'ready');
  const canRetry = !item.blocked && (item.state === 'ignored' || (check && (item.failed || !item.body)));
  const status = check ? '需核对' : tabNames[item.state];
  const Icon = check ? CircleAlert : done ? CheckCheck : item.state === 'ready' ? CircleCheck : Clock3;
  const title = done ? '再次复制' : '确认并复制';
  return (
    <>
      <div className="read" key={edit ? 'edit' : view}>
        <div className="inner">
          <div className="between wrap">
            <div className="row meta wrap">
              <span className={check ? 'badge warn' : 'badge'}>
                <Icon />
                {status}
              </span>
              <SlackMark />
              <span className="source">{item.channel ? '# ' + item.channel : 'Slack'}</span>
              {item.who && <span>{item.who}</span>}
              <span>{displayTime(item.updated)}</span>
            </div>
            <button className="linkbtn" onClick={source}>
              查看原讨论
              <ArrowUpRight />
            </button>
          </div>
          {item.reason && (
            <div className="brief">
              <Sparkles />
              <span>
                <strong>翻译要求</strong>
                {item.reason}
              </span>
            </div>
          )}
          {(check || item.warnings.length > 0) && (
            <div className="warning" role="status">
              {item.blocked && <p>该任务已暂缓，核实原讨论后请刷新状态。</p>}
              {item.progress && (
                <p>
                  <strong>{item.progress}</strong>
                </p>
              )}
              {item.warnings.map((w, i) => (
                <p key={i}>{w}</p>
              ))}
              {!item.progress && !item.warnings.length && !item.blocked && (
                <p>请核对原讨论和译稿，再继续审核。</p>
              )}
            </div>
          )}
          {item.suggestion && check && (
            <div className="problem">
              <details>
                <summary className="linkbtn">查看新建议稿</summary>
                <p className="saved">{item.suggestion}</p>
                {!item.blocked && !edit && (
                  <button className="sub" disabled={busy} onClick={() => act('adopt')}>
                    采用新建议稿
                  </button>
                )}
              </details>
            </div>
          )}
          {!!item.body && (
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
                canEdit && (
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
          {edit ? (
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
                <History item={item} />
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
                  {!item.body && !check && <p className="muted">{item.progress || status}</p>}
                  <div className="prose">
                    {paragraphs(item.body || item.source).map((p, i) => (
                      <p key={i}>{p}</p>
                    ))}
                  </div>
                </div>
              )}
              {view !== 'stages' && (
                <div className="checks">
                  {item.manual && (
                    <span>
                      <PenLine />
                      手动修改已保存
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
        {edit ? (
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
                稍后核对
              </button>
            )}
            <div className="row wrap">
              {check && item.state !== 'ignored' && (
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
                  手动补做
                </button>
              )}
              {check && item.body && !item.blocked && !item.failed && (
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
