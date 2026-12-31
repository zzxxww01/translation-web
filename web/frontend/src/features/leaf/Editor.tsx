import { Delivery } from './Delivery';
import { jobName, jobProgress, jobSubject, textSubject, staleOutputs } from './workflow';
import type { DeliveryMap } from './api';
import { TermCheck } from '@/features/glossary/TermCheck';
import { useEffect, useRef, useState } from 'react';
import { Link, useBeforeUnload, useBlocker } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { slackInboxApi } from '../slack/inbox/api';
import { findArticleLinks } from '../slack/inbox/articleLinks';
import { ArticleImportButtons } from '../slack/inbox/ArticleImportButtons';
import { ACTION_LABEL } from '../slack/inbox/mediaLinks';
import { address, clock, notice, states, tool, toolName, type Asset, type Project, type Cue } from './api';

type Edit = (body: object) => Promise<boolean>;
const time = (ts: number) => new Date(ts * 1000).toLocaleString('zh-CN');
const copy = (v: string) =>
  navigator.clipboard.writeText(v).then(
    () => toast.success('已复制'),
    () => toast.error('请选中文字复制'),
  );
function Thread({ c, t }: { c: string; t: string }) {
  const { data } = useQuery({
    queryKey: ['leaf-articles', c, t],
    queryFn: () => slackInboxApi.replies(c, t),
    staleTime: 60000,
  });
  const links = findArticleLinks(data?.messages ?? []);
  return (
    <div className="buttons">
      <Link to={'/slack?tc=' + c + '&t=' + t}>Slack 原帖 ↗</Link>
      <Link to={'/slack?tc=' + c + '&t=' + t + '&mode=translate'}>帖子翻译与图片</Link>
      {links.length > 0 && (
        <ArticleImportButtons links={links} source={{ channel_id: c, thread_ts: t, channel_name: '' }} />
      )}
    </div>
  );
}
export function Editor({
  p,
  jobId,
  assets,
  deliveries,
  busy,
  edit,
  next,
}: {
  p: Project;
  jobId?: string | null;
  assets: Record<string, Asset>;
  deliveries?: DeliveryMap;
  busy: boolean;
  edit: Edit;
  next?: () => void;
}) {
  const run: Edit = (body) => edit({ project: p.id, rev: p.rev, ...body });
  const [title, rename] = useState(p.title),
    [body, write] = useState(p.body),
    [skip, hide] = useState(p.skip);
  const [version, choose] = useState(''),
    [url, setUrl] = useState('');
  const valid = p.jobs
    .filter((j) => p.assets.includes(j.asset) && j.files.length && !j.stale && j.state === 'done')
    .reverse();
  const a = assets[p.primary];
  const blocked = !!(p.hold || p.attention || p.correction);
  const text = textSubject(p);
  const dirty = title !== p.title || body !== p.body || skip.join() !== p.skip.join();
  const [scriptDirty, setScriptDirty] = useState(false);
  const blocker = useBlocker(({ nextLocation, currentLocation }) =>
    (dirty || scriptDirty) &&
    (nextLocation.pathname !== currentLocation.pathname || new URLSearchParams(nextLocation.search).get('p') !== p.id) &&
    !window.confirm('还有未保存的项目修改，确定离开吗？'));
  useEffect(() => {
    if (blocker.state === 'blocked') blocker.reset();
  }, [blocker]);
  useBeforeUnload(event => {
    if (dirty || scriptDirty) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  const destination = p.jobs.find(j => j.id === jobId);
  const jobRef = useRef<HTMLDivElement>(null);
  const scriptRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (jobId && destination?.state !== 'done') jobRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [jobId, destination?.state]);
  const stale = staleOutputs(p);

  return (
    <>
      <div className="line">
        <div>
          {p.threads.map(([c, t]) => (
            <Thread key={c + t} c={c} t={t} />
          ))}
        </div>
        {next && <button onClick={next}>下一条 →</button>}
        {destination && <div className="buttons">
          {a && <button onClick={() => scriptRef.current?.scrollIntoView({ block: 'start' })}>逐句校对</button>}
          <button onClick={() => jobRef.current?.scrollIntoView({ block: 'center' })}>
            {destination.state === 'done' ? '定位本次成品' : '定位制作进度'}
          </button>
        </div>}
      </div>
      <h1>{p.title}</h1>
      {jobId && !destination && <p className="warn" role="alert">原制作记录已不可用，请返回工作台刷新任务。</p>}
      {stale.length > 0 && (
        <div className="warn card">
          <strong>{stale.length} 版需更新</strong>
          {stale.map((j) => (
            <a key={j.id} href={'#job-' + j.id}>
              {jobName(j)} · v{j.rev} · {j.id.slice(0, 8)} ↓
            </a>
          ))}
        </div>
      )}
      {p.hold && (
        <div className="warn card">
          <strong>暂停发布 {p.correction ? '· 检查是否需要更正' : ''}</strong>
          <p>
            {p.hold.author} · {time(+p.hold.ts)} · <a href={p.hold.link}>原帖 ↗</a>
          </p>
          <details>
            <summary>查看暂停依据</summary>
            <p>{p.hold.text}</p>
          </details>
          <button
            onClick={() => {
              const evidence = prompt('请先查看后续讨论，填写解除暂停的依据');
              if (evidence) void run({ op: 'resume', reviewed: true, body: evidence });
            }}
          >
            核对后解除暂停
          </button>
        </div>
      )}
      {(p.attention || (!p.hold && p.correction)) && (
        <div className="warn card">
          {p.correction ? '检查是否需要更正 · ' : ''}
          {p.attention?.flag} {p.attention?.text} {p.attention?.files.join('、')}{' '}
          <button onClick={() => void run({ op: 'ack' })}>已核对</button>
        </div>
      )}
      <div className={a ? 'columns' : 'columns text-only'}>
        <div>
          {a && (
            <Studio
              key={p.id + ':' + p.rev}
              p={p}
              assets={assets}
              run={run}
              busy={busy}
              title={title}
              body={body}
              scriptRef={scriptRef}
              onDirty={setScriptDirty}
            />
          )}
          {!a && <Link to={'/workbench?pick=1&p=' + p.id}>补关联音视频或英文稿 +</Link>}
          <details className="card" open={!a}>
            <summary>原帖更新 · 选题与术语</summary>
            <div className="discussion">
              {p.discussion.map((n, i) => (
                <p key={i}>
                  <small>
                    {time(+n.ts)} · {n.author} {n.flag}
                  </small>
                  <br />
                  {n.text} {n.files.join('、')}
                </p>
              ))}
            </div>
            <input aria-label="标题" value={title} onChange={(e) => rename(e.target.value)} />
            <textarea
              placeholder="正文、术语和排期备注"
              value={body}
              onChange={(e) => write(e.target.value)}
            />
            <div className="buttons">
              {['正文', '图片', '视频'].map((k) => (
                <label key={k}>
                  <input
                    type="checkbox"
                    checked={skip.includes(k)}
                    onChange={(e) => hide(e.target.checked ? [...skip, k] : skip.filter((v) => v !== k))}
                  />{' '}
                  跳过{k}
                </label>
              ))}
            </div>
            <div className="buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => void run({ op: 'notes', title, body, skip })}
              >
                保存
              </button>
              {text && !dirty && (
                <Delivery subject={text} entries={deliveries} title={p.title} blocked={blocked} />
              )}
              {!p.assets.length && (dirty || !text) && <small>保存正文后可提交审核</small>}
              <button onClick={() => void copy(title)}>复制标题</button>
              <button onClick={() => void copy(body)}>复制正文</button>
            </div>
          </details>
          <div className="card">
            <h3>制作记录与成品</h3>
            {!p.jobs.length && <p>还没有制作记录</p>}
            {p.jobs
              .slice()
              .reverse()
              .map((j) => (
                <div className="job" id={'job-' + j.id} key={j.id} data-current={j.id === jobId || undefined}
                  ref={j.id === jobId ? jobRef : undefined}>
                  <div className="line">
                    <b>
                      {ACTION_LABEL[j.action as keyof typeof ACTION_LABEL] ??
                        (j.action === 'fetch' ? '取回素材' : '导出成品')}{' '}
                      · v{j.rev}
                    </b>
                    <em>{j.stale ? '需更新' : states[j.state]}</em>
                  </div>
                  <small>
                    {assets[j.asset]?.label} · {jobProgress(j, { assets, projects: {} })}{' '}
                    {j.finished ? time(j.finished) : ''}{' '}
                    {j.options.end ? clock(j.options.start ?? 0) + ' – ' + clock(j.options.end) : ''}
                  </small>
                  {j.files.length > 0 && (
                    <p>
                      <small>可用于小红书、微信、B 站 · 版本 {j.id.slice(0, 8)}</small>
                    </p>
                  )}
                  {j.error && <p role="alert">{j.error}</p>}
                  {j.sample && <audio controls src={address(p, j, j.sample) + '?preview=true'} />}
                  <div className="buttons">
                    {valid.includes(j) && (
                      <Delivery
                        subject={jobSubject(p, j)}
                        entries={deliveries}
                        title={jobName(j) + ' · v' + j.rev + ' · ' + j.files[0]}
                        blocked={blocked}
                      />
                    )}
                    {j.run_id && (
                      <Link to={'/skills?run=' + j.run_id}>
                        {j.harness} · {j.state === 'waiting' ? '审稿与确认' : '打开对话'} ↗
                      </Link>
                    )}
                    {['failed', 'cancelled'].includes(j.state) ? (
                      <button disabled={busy} onClick={() => void run({ op: 'retry', job: j.id })}>
                        从失败步骤继续
                      </button>
                    ) : (
                      j.state !== 'done' && (
                        <button disabled={busy} onClick={() => void run({ op: 'cancel', job: j.id })}>
                          取消
                        </button>
                      )
                    )}
                    {j.files.map((name) => (
                      <a key={name} download href={address(p, j, name)}>
                        {name} ↓
                      </a>
                    ))}
                    {j.files.some((f) => f.endsWith('.mp4') || f.endsWith('.mp3')) && (
                      <details>
                        <summary>预览成品</summary>
                        {j.files.map((f) =>
                          f.endsWith('.mp4') ? (
                            <video
                              key={f}
                              controls
                              preload="none"
                              playsInline
                              src={address(p, j, f) + '?preview=true'}
                            />
                          ) : f.endsWith('.mp3') ? (
                            <audio key={f} controls preload="none" src={address(p, j, f) + '?preview=true'} />
                          ) : null,
                        )}
                      </details>
                    )}
                    {j.options.title && (
                      <button onClick={() => void copy(j.options.title + '\n' + j.options.body)}>
                        复制片段文案
                      </button>
                    )}
                  </div>
                </div>
              ))}
          </div>
          <div className="card">
            <h3>手动发布记录</h3>
            <small>只登记已发布的版本，不会代发。可按平台分别撤销。</small>
            {a ? (
              <select aria-label="发布版本" value={version} onChange={(e) => choose(e.target.value)}>
                <option value="">选择成品版本</option>
                {valid.map((j) => (
                  <option value={j.id} key={j.id}>
                    v{j.rev} · {j.files[0]} · {time(j.finished)}
                  </option>
                ))}
              </select>
            ) : (
              <input placeholder="图文版本" value={version} onChange={(e) => choose(e.target.value)} />
            )}
            <input placeholder="发布链接（可选）" value={url} onChange={(e) => setUrl(e.target.value)} />
            {['小红书', '微信', 'B 站'].map((platform) => {
              const record = p.publications[platform];
              return (
                <div className="line job" key={platform}>
                  <span>
                    {platform}{' '}
                    {record && (
                      <small>
                        {time(record.at)} · {record.version.slice(0, 8)}{' '}
                        {record.url && <a href={record.url}>查看</a>}
                      </small>
                    )}
                  </span>
                  <button
                    disabled={busy || (!record && (!!p.hold || !version))}
                    onClick={() =>
                      void run({
                        op: record ? 'undo' : 'publish',
                        platform,
                        url,
                        job: a ? version : '',
                        version,
                      })
                    }
                  >
                    {record ? '撤销' : '已手动发布'}
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </>
  );
}

function Studio({
  p,
  assets,
  run,
  busy,
  title,
  body,
  scriptRef,
  onDirty,
}: {
  p: Project;
  assets: Record<string, Asset>;
  run: Edit;
  busy: boolean;
  title: string;
  body: string;
  scriptRef: React.RefObject<HTMLDivElement | null>;
  onDirty: (value: boolean) => void;
}) {
  const [aid, select] = useState(p.primary);
  const [playing, setPlaying] = useState(false);
  const [dialogue, setDialogue] = useState(false);
  const [clipTitle, setClipTitle] = useState('');
  const [clipBody, setClipBody] = useState('');
  const a = assets[aid],
    base = assets[p.clock];
  const offset = aid === p.clock ? 0 : p.alignment[aid]?.offset;
  const [rows, set] = useState(p.rows),
    [q, search] = useState(''),
    [replacement, replace] = useState(''),
    [zh, only] = useState(false);
  const [mode, setMode] = useState(p.mode);
  const [position, seek] = useState(0),
    [start, from] = useState(0),
    [end, to] = useState(0),
    [loop, repeat] = useState(false);
  const [margin, bottom] = useState(18),
    [checked, review] = useState(false);
  const [selected, mark] = useState<number | null>(null);
  const player = useRef<HTMLVideoElement>(null);
  const duration = base.duration || 0;
  const finish = end || Math.max(0, Math.min(duration, (a.duration || duration) - (offset ?? 0)));
  const dirty = (rows !== p.rows && JSON.stringify(rows) !== JSON.stringify(p.rows)) || p.mode !== mode;
  useEffect(() => {
    onDirty(dirty);
    return () => onDirty(false);
  }, [dirty, onDirty]);
  const active = rows.find((r) => r.start <= position && position < r.end);
  const update = (i: number, values: Partial<Cue>) => {
    set(rows.map((r, k) => (k === i ? { ...r, ...values } : r)));
    review(false);
  };
  const play = (v: number) => {
    if (player.current) {
      player.current.currentTime = Math.max(0, v + (offset ?? 0));
      void player.current.play();
    }
  };
  const startJob = (action: string) => run({ op: 'start', asset: aid, action, ...tool(action) });
  const exportFile = (kind: string) =>
    run({
      op: 'render',
      asset: aid,
      kind,
      start,
      end: finish,
      margin,
      reviewed: checked,
      dialogue: dialogue && aid !== p.clock ? p.clock : '',
      title: clipTitle || title,
      body:
        clipBody ||
        body ||
        rows
          .filter((r) => r.start < finish && r.end > start)
          .map((r) => r.zh)
          .join(''),
    });
  const disabled = busy || dirty || !rows.length || offset == null;
  return (
    <>
      <div className="studio">
        <div className="player">
          {a.state === 'ready' ? (
            <>
              <div className="frame">
                {a.width === 0 && (
                  <svg viewBox="0 0 400 80" aria-label="音频波形">
                    {a.wave?.map((n, i, all) => (
                      <line
                        key={i}
                        x1={(i * 400) / all.length}
                        x2={(i * 400) / all.length}
                        y1={40 - (38 * n) / Math.max(...all, 1)}
                        y2={40 + (38 * n) / Math.max(...all, 1)}
                        stroke={i / all.length < position / duration ? '#80ede5' : '#a2aee0'}
                      />
                    ))}
                  </svg>
                )}
                <video
                  key={aid}
                  ref={player}
                  playsInline
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                  onEnded={() => {
                    if (loop) play(start);
                  }}
                  preload="metadata"
                  className={a.width ? '' : 'audio-only'}
                  src={'/api/leaf/assets/' + aid}
                  onLoadedMetadata={(e) => {
                    e.currentTarget.currentTime = Math.max(0, position + (offset ?? 0));
                  }}
                  onTimeUpdate={(e) => {
                    const v = e.currentTarget.currentTime - (offset ?? 0);
                    seek(v);
                    if (loop && v >= finish) play(start);
                  }}
                />
                {active && offset != null && (
                  <span className="caption" style={{ bottom: (a.width ? margin / 2.88 : 45) + '%' }}>
                    {active.screen || active.zh}
                  </span>
                )}
              </div>
              <input
                aria-label="播放进度"
                type="range"
                min={0}
                max={a.duration}
                step=".01"
                value={Math.max(0, position + (offset ?? 0))}
                onChange={(e) => {
                  if (player.current) player.current.currentTime = +e.target.value;
                }}
              />
              <div className="line">
                <button
                  onClick={() => {
                    const v = player.current;
                    if (v?.paused) void v.play();
                    else v?.pause();
                  }}
                >
                  {playing ? '暂停' : '播放'}
                </button>
                <button onClick={() => play(position - 5)}>− 5 秒</button>
                <span>
                  {clock(position)} / {clock(duration)}
                </span>
                <button onClick={() => play(position + 5)}>+ 5 秒</button>
              </div>
            </>
          ) : (
            <p>
              {a.label} · {a.received ? Math.round(a.received / 1048576) + ' MiB' : '尚未取回'}{' '}
              {a.file_id && <button onClick={() => void run({ op: 'fetch', asset: aid })}>取回素材</button>}
            </p>
          )}
        </div>
        <div className="card">
          <div className="line">
            <h3>素材与时间轴</h3>
            <Link to={'/workbench?pick=1&p=' + p.id}>补关联 +</Link>
          </div>
          {p.assets.map((k) => {
            const f = assets[k];
            const sync = p.alignment[k];
            return (
              <div className="job" key={k}>
                <div className="buttons">
                  <button
                    aria-pressed={aid === k}
                    disabled={f.kind === 'script'}
                    onClick={() => {
                      select(k);
                      setDialogue(false);
                      setPlaying(false);
                      review(false);
                    }}
                  >
                    {f.label}
                  </button>
                  <small>
                    {f.duration ? clock(f.duration) : f.state === 'ready' ? '已取回' : '待取回'}{' '}
                    {f.width ? f.width + '×' + f.height : ''}{' '}
                    {p.clock === k ? '对白基准' : p.primary === k ? '主版本' : ''}
                  </small>
                  {f.kind !== 'script' && p.primary !== k && (
                    <button onClick={() => void run({ op: 'primary', asset: k })}>设主版本</button>
                  )}
                  {k !== p.clock && (
                    <button
                      onClick={() => {
                        select(p.clock);
                        void run({ op: 'detach', asset: k });
                      }}
                    >
                      撤销关联
                    </button>
                  )}
                </div>
                {sync && (
                  <div>
                    <b>{sync.offset == null ? '需重新对齐' : '已校时 ' + sync.offset + ' 秒'}</b>
                    {sync.points?.map((v, i) => (
                      <small key={i}>
                        {clock(v.at)} {v.offset == null ? '存疑' : v.offset + 's'}
                      </small>
                    ))}
                    <button
                      onClick={() => {
                        const value = prompt('已试听核对的偏移秒数，片头增加填正数');
                        if (value?.trim())
                          void run({ op: 'align', asset: k, offset: Number(value), reviewed: true });
                      }}
                    >
                      手动校时
                    </button>
                  </div>
                )}
              </div>
            );
          })}
          {a.speech && <p role="alert">{a.speech}</p>}
          <small>{notice}</small>
          <div className="buttons">
            {(a.state === 'ready' && !a.audio
              ? ['transcript']
              : ['transcript', 'podcast', ...(a.kind === 'video' ? ['subtitle', 'short'] : [])]
            ).map((k) => (
              <button key={k} disabled={busy || dirty || offset == null} onClick={() => void startJob(k)}>
                {k === 'podcast'
                  ? '制作中文试听'
                  : k === 'transcript' && !a.audio && a.state === 'ready'
                    ? '翻译画面文字'
                    : ACTION_LABEL[k as keyof typeof ACTION_LABEL]}{' '}
                · {toolName(k)}
              </button>
            ))}
          </div>
        </div>
        <div className="card">
          <h3>选段与导出</h3>
          <input
            placeholder="片段标题（默认用项目标题）"
            value={clipTitle}
            onChange={(e) => setClipTitle(e.target.value)}
          />
          <textarea
            placeholder="片段文案（默认用项目正文或选段中文）"
            value={clipBody}
            onChange={(e) => setClipBody(e.target.value)}
          />
          {!!a.width && base.audio && aid !== p.clock && (
            <label>
              <input type="checkbox" checked={dialogue} onChange={(e) => setDialogue(e.target.checked)} />{' '}
              导出视频使用 {base.label} 对白
            </label>
          )}
          <small>点两句选连续范围，拖动调整。时间按原片秒数。</small>
          <div className="line">
            <input
              aria-label="片段起点"
              type="range"
              min={0}
              max={duration}
              step=".01"
              value={start}
              onChange={(e) => {
                from(+e.target.value);
                review(false);
              }}
            />
            {start.toFixed(2)}
          </div>
          <div className="line">
            <input
              aria-label="片段终点"
              type="range"
              min={0}
              max={duration}
              step=".01"
              value={finish}
              onChange={(e) => {
                to(+e.target.value);
                review(false);
              }}
            />
            {finish.toFixed(2)}
          </div>
          <div className="buttons">
            <button
              onClick={() => {
                repeat(!loop);
                if (!loop) play(start);
              }}
            >
              {loop ? '停止循环' : '循环试听'}
            </button>
            <button
              onClick={() => {
                from(0);
                to(0);
                mark(null);
              }}
            >
              选整期
            </button>
          </div>
          {!!a.width && (
            <>
              <label>
                字幕距底部
                <input
                  type="range"
                  min="8"
                  max="110"
                  value={margin}
                  onChange={(e) => {
                    bottom(+e.target.value);
                    review(false);
                  }}
                />
              </label>
              <label>
                <input type="checkbox" checked={checked} onChange={(e) => review(e.target.checked)} />{' '}
                已核对原字幕遮挡、断句与切换点
              </label>
            </>
          )}
          <div className="buttons">
            <button disabled={disabled} onClick={() => void exportFile('text')}>
              SRT 与中英稿、录制稿
            </button>
            {a.audio && (
              <button disabled={disabled} onClick={() => void exportFile('audio')}>
                原声 MP3
              </button>
            )}
            {!!a.width && (
              <button
                className="primary"
                disabled={disabled || !checked}
                onClick={() => void exportFile('video')}
              >
                原画幅中文字幕 MP4
              </button>
            )}
          </div>
        </div>
      </div>
      <div className="card script" ref={scriptRef}>
        <div className="line">
          <h3>逐句校对 · v{p.rev}</h3>
          <button onClick={() => only(!zh)}>{zh ? '中英对照' : '只看中文'}</button>
          <button
            className="primary"
            disabled={busy || !rows.length}
            onClick={() => void run(dirty ? { op: 'save', rows, mode } : { op: 'review' })}
          >
            {dirty ? '保存主稿' : p.reviewed ? '已校对' : '确认校对'}
          </button>
        </div>
        <div className="buttons">
          <select value={mode} aria-label="内容来源" onChange={(e) => setMode(e.target.value)}>
            {['对白', '画面文字', '创作解说'].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
          <TermCheck
            key={p.id}
            short
            rows={rows.flatMap((r, i) =>
              (['zh', 'screen'] as const).map((field) => ({
                key: i + '-' + field,
                source: r.en,
                text: r[field] || '',
                label: clock(r.start) + (field === 'zh' ? ' 全文' : ' 上屏稿'),
              })),
            )}
            locate={(key) => {
              search('');
              only(false);
              requestAnimationFrame(() =>
                document.getElementById('cue-' + key.split('-')[0])?.scrollIntoView({ block: 'center' }),
              );
            }}
            apply={(changes) => {
              const changed = new Map(changes.map((c) => [c.key, c.after]));
              set(
                rows.map((r, i) => ({
                  ...r,
                  zh: changed.get(i + '-zh') ?? r.zh,
                  screen: changed.get(i + '-screen') ?? r.screen,
                })),
              );
              review(false);
            }}
          />
          <input placeholder="搜索双语稿" value={q} onChange={(e) => search(e.target.value)} />
          <input placeholder="替换为" value={replacement} onChange={(e) => replace(e.target.value)} />
          <button
            disabled={!q}
            onClick={() => {
              set(
                rows.map((r) => ({
                  ...r,
                  zh: r.zh.replaceAll(q, replacement),
                  screen: r.screen.replaceAll(q, replacement),
                })),
              );
              review(false);
            }}
          >
            替换中文
          </button>
        </div>
        {!rows.length && <p className="empty">取回素材后生成双语稿，或从当前时间添加第一句。</p>}
        {rows.map((r, i) =>
          q && !(r.en + r.zh + r.speaker).includes(q) ? null : (
            <div id={'cue-' + i} key={i} className={'cue ' + (active === r ? 'playing' : '')}>
              <div className="buttons">
                <button disabled={offset == null} onClick={() => play(r.start)}>
                  {clock(r.start)} ▶
                </button>
                <input
                  aria-label="说话人"
                  placeholder="讲者"
                  value={r.speaker}
                  onChange={(e) => update(i, { speaker: e.target.value })}
                />
                <button
                  aria-pressed={selected === i}
                  onClick={() => {
                    const first = selected ?? i;
                    from(rows[Math.min(first, i)].start);
                    to(rows[Math.max(first, i)].end);
                    mark(selected == null ? i : null);
                  }}
                >
                  选段
                </button>
                <button onClick={() => play(Math.max(0, r.end - 0.6))}>看切换</button>
              </div>
              {!zh && (
                <textarea
                  aria-label="英文"
                  className="en"
                  value={r.en}
                  onChange={(e) => update(i, { en: e.target.value })}
                />
              )}
              <textarea
                aria-label="中文全文"
                value={r.zh}
                onChange={(e) => update(i, { zh: e.target.value })}
              />
              <details>
                <summary>
                  时间与上屏稿 · {r.start} – {r.end}
                </summary>
                <div className="buttons">
                  {(['start', 'end'] as const).map((k) => (
                    <input
                      key={k}
                      type="number"
                      step=".01"
                      aria-label={k}
                      value={r[k]}
                      onChange={(e) => update(i, { [k]: +e.target.value })}
                    />
                  ))}
                  <button
                    onClick={() => {
                      set(rows.filter((v) => v !== r));
                      mark(null);
                      review(false);
                    }}
                  >
                    移除这句
                  </button>
                </div>
                <textarea
                  placeholder="可选上屏稿，保留全文和数字"
                  value={r.screen}
                  onChange={(e) => update(i, { screen: e.target.value })}
                />
              </details>
            </div>
          ),
        )}
        <div className="buttons">
          <button
            onClick={() => {
              set(
                [
                  ...rows,
                  {
                    start: +position.toFixed(3),
                    end: Math.min(position + 2, duration),
                    speaker: '',
                    zh: '',
                    en: '',
                    screen: '',
                  },
                ].sort((x, y) => x.start - y.start),
              );
              review(false);
            }}
          >
            ＋ 添加一句
          </button>
          {p.history
            .filter((h) => h.rev)
            .map((h) => (
              <button key={h.rev} onClick={() => void run({ op: 'restore', version: String(h.rev), mode })}>
                恢复 v{h.rev}
              </button>
            ))}
        </div>
      </div>
    </>
  );
}
