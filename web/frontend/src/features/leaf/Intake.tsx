import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as Dialog from '@radix-ui/react-dialog';
import {
  CalendarClock,
  Check,
  ChevronDown,
  ChevronRight,
  CirclePause,
  Clapperboard,
  FileText,
  Inbox,
  MessageSquareText,
  RefreshCw,
  Settings2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { apiClient } from '@/shared/api/client';
import type { Board } from './api';
import './intake.css';

type Ref = { id: string; sig: string };
type Source = {
  id: string;
  channel: string;
  thread: string;
  label: string;
  kind: string;
  at: number;
  size: number;
  owners: string[];
  clip: boolean;
  family: string;
  revision: number;
};
type Item = Ref & {
  channel: string;
  thread: string;
  name: string;
  title: string;
  kind: 'media' | 'article' | 'post' | 'check';
  at: number;
  reason: string;
  quote: string;
  ai?: boolean;
  hold: boolean;
  edited: boolean;
  approved: boolean;
  direct: boolean;
  known: boolean;
  quiet: boolean;
  draft: boolean;
  sent: boolean;
  runs: number;
  projects: string[];
  articles: { url: string; label: string; project: string }[];
  files: Source[];
  related: string[];
  outputs?: string[];
  due?: { label: string; at: number };
};
type Job = Ref & {
  title: string;
  message: string;
  state: string;
  op: string;
  channel: string;
  thread: string;
  updated: number;
  project?: string;
  article_id?: string;
  run?: string;
  clip_projects?: Record<string, string>;
  texts?: Record<string, string>;
};
type Auto = { auto_translate_mentions: boolean; auto_translate_repost: boolean };
type Result = {
  items: Item[];
  jobs: Job[];
  checked: number;
  scanning: boolean;
  warning: string;
  total: number;
  settings: Auto;
  summary: {
    new: number;
    pending: number;
    due: number;
    done: number;
    holds: number;
    changed: number;
    errors: number;
  };
};
type Command = Ref & { op: string; [k: string]: unknown };
type Execute = (cmd: Command[]) => Promise<boolean>;
const path = '/leaf/inbox';
const order = ['待确认', '派发中', '已处理', '已收起'] as const;
type Tab = (typeof order)[number];
const running = (j: Job) => !['done', 'ignored'].includes(j.state);
const moment = (ts: number) =>
  new Date(ts * 1000).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
const slack = (r: Item | Job, translate = false) =>
  '/slack?' +
  new URLSearchParams({ tc: r.channel, t: r.thread, ...(translate ? { mode: 'translate' } : {}) });
const canTranslate = (r: Item) => r.kind === 'post' && !r.draft && !r.sent && !r.hold && !r.approved;
const command = (r: Ref, op: string) => ({ id: r.id, sig: r.sig, op });
const choice = {
  transcript: '双语稿',
  subtitle: '双语字幕视频',
  podcast: '中文播客',
  short: '短视频',
  wechat: '公众号文章草稿',
  copy: '社交媒体文案',
};
const stateNames: Record<string, string> = {
  queued: '排队中',
  running: '处理中',
  waiting: '跟进中',
  retry: '稍后重试',
  failed: '需处理',
  done: '已完成',
  ignored: '已忽略',
};
const jobLink = (j: Job) =>
  j.project
    ? '/media?p=' + j.project
    : j.article_id
      ? '/articles/' + j.article_id
      : slack(j, j.op === 'post');
const sourceName = (f: Source) =>
  f.label + (f.size ? ' · ' + (f.size / 1048576).toFixed(1) + ' MB' : '') + ' · ' + moment(f.at);
const sourceOrder = (a: Source, b: Source) =>
  Number(a.clip) - Number(b.clip) ||
  Number(b.kind === 'video') - Number(a.kind === 'video') ||
  b.revision - a.revision ||
  b.at - a.at;
function Production({
  r,
  items,
  board,
  run,
  busy,
}: {
  r: Item;
  items: Item[];
  board?: Board;
  run: Execute;
  busy: boolean;
}) {
  const neighbors = items.filter((x) => r.related.includes(x.id) && !x.hold);
  const files = [...r.files, ...neighbors.flatMap((x) => x.files)];
  const playable = files.filter((x) => x.kind !== 'script').sort(sourceOrder);
  const base = r.files.filter((f) => f.kind !== 'script').sort(sourceOrder)[0];
  const group = base?.family ? files.filter((f) => f.family === base.family) : r.files;
  const suggested = group.filter((f) => f.kind !== 'script').sort(sourceOrder)[0] ?? base;
  const companion = (kind: string) => {
    const matches = group.filter((f) => f.kind === kind && f.id !== suggested?.id);
    return matches.length === 1 ? matches[0].id : '';
  };
  const [main, setMain] = useState(suggested?.id ?? '');
  const [audio, setAudio] = useState(companion('audio')),
    [script, setScript] = useState(companion('script')),
    [project, setProject] = useState('');
  const [clips, setClips] = useState<string[]>(
    group
      .filter((f) => f.clip && f.id !== suggested?.id)
      .slice(0, 10)
      .map((f) => f.id),
  );
  const video = files.find((x) => x.id === main)?.kind === 'video';
  const [outputs, setOutputs] = useState<string[]>(
    Array.from(
      new Set(
        [
          'transcript',
          ...(r.outputs?.length ? r.outputs : video ? ['subtitle'] : ['podcast']),
          ...(audio ? ['podcast'] : []),
          ...(clips.length ? ['short'] : []),
        ].filter((x) => video || !['subtitle', 'short'].includes(x)),
      ),
    ),
  );
  const toggle = (xs: string[], v: string) => (xs.includes(v) ? xs.filter((x) => x !== v) : [...xs, v]);
  const selected = files.find((f) => f.id === main);
  const projects = Object.values(board?.projects ?? {});
  const owner = projects.find((p) => selected?.owners.includes(p.id));
  const options = (list: Source[]) =>
    list.map((f) => (
      <option key={f.id} value={f.id}>
        {f.thread !== r.thread ? '其他讨论 · ' : ''}
        {sourceName(f)}
      </option>
    ));
  const cuts = playable.filter((f) => f.kind === 'video' && f.id !== main);
  return (
    <div className="production-form">
      <h3>节目素材</h3>
      {neighbors.length > 0 && (
        <div className="note">
          发现 {neighbors.length} 条相关讨论。已按文件名和版本推荐素材，确认前请核对是否同一期。
          {neighbors.map((v) => (
            <Link key={v.id} to={slack(v)}>
              {v.title} ↗
            </Link>
          ))}
        </div>
      )}
      <label>
        主素材
        <select
          value={main}
          onChange={(e) => {
            setMain(e.target.value);
            setAudio('');
            setScript('');
            setClips([]);
            setProject('');
            setOutputs(['transcript']);
          }}
        >
          {options(playable)}
        </select>
      </label>
      {playable
        .filter(
          (f) =>
            f.id !== main &&
            f.kind === 'video' &&
            !f.clip &&
            selected?.family &&
            selected.family === f.family,
        )
        .map((f) => (
          <div key={f.id} className="note">
            其他版本 · {sourceName(f)}
          </div>
        ))}
      <label>
        保存到
        <select value={project} onChange={(e) => setProject(e.target.value)}>
          <option value="">{owner ? '已有项目 · ' + owner.title : '新建节目，已收录则打开原项目'}</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {r.projects.includes(p.id) ? '同一讨论 · ' : ''}
              {p.title}
            </option>
          ))}
        </select>
      </label>
      {files.some((f) => f.kind === 'script') && (
        <label>
          英文稿
          <select value={script} onChange={(e) => setScript(e.target.value)}>
            <option value="">使用原声转写</option>
            {options(files.filter((f) => f.kind === 'script'))}
          </select>
        </label>
      )}
      <h3>制作内容</h3>
      <div className="output-grid">
        {Object.entries(choice).map(([key, label]) => (
          <label key={key}>
            <input
              type="checkbox"
              checked={outputs.includes(key)}
              disabled={key === 'transcript' || (!video && ['subtitle', 'short'].includes(key))}
              onChange={() => setOutputs(toggle(outputs, key))}
            />
            {label}
          </label>
        ))}
      </div>
      {outputs.includes('podcast') && files.some((f) => f.kind === 'audio' && f.id !== main) && (
        <label>
          播客音源
          <select value={audio} onChange={(e) => setAudio(e.target.value)}>
            <option value="">主素材原声</option>
            {options(files.filter((f) => f.kind === 'audio' && f.id !== main))}
          </select>
        </label>
      )}
      {outputs.includes('short') && (
        <fieldset>
          <legend>短视频源文件</legend>
          {cuts.map((f) => (
            <label key={f.id}>
              <input
                type="checkbox"
                checked={clips.includes(f.id)}
                onChange={() => setClips(toggle(clips, f.id))}
              />
              {f.thread !== r.thread ? '其他讨论 · ' : ''}
              {sourceName(f)}
            </label>
          ))}
          <small>
            {clips.length ? '所选短片各自制作，独立核对时间轴。' : '未另选文件时，使用主视频制作短视频版本。'}
          </small>
        </fieldset>
      )}
      <p className="note">
        确认后取回所选素材，由 Codex 生成或复用双语稿。主稿校对通过后继续制作，配音试听仍需确认。转写使用
        Gemini，配音使用百炼。不会自动发布。
      </p>
      <button
        className="primary"
        disabled={busy || !main || !board || clips.length > 10}
        onClick={() =>
          void run([
            {
              ...command(r, 'media'),
              main,
              script,
              project,
              audio: outputs.includes('podcast') ? audio : '',
              outputs,
              clips: outputs.includes('short') ? clips : [],
            },
          ])
        }
      >
        确认制作{outputs.includes('short') && clips.length ? ' · ' + clips.length + ' 条短片' : ''}
      </button>
    </div>
  );
}
function Detail({
  r,
  items,
  board,
  run,
  busy,
}: {
  r: Item;
  items: Item[];
  board?: Board;
  run: Execute;
  busy: boolean;
}) {
  return (
    <>
      <h3>{r.title}</h3>
      <div className="note">
        #{r.name} · {moment(r.at)} · {r.ai ? 'AI 建议' : '规则识别'}
        {r.direct ? ' · 直接提到你' : ''}
      </div>
      <blockquote>{r.quote || r.reason}</blockquote>
      <div className="buttons">
        <Link to={slack(r)}>查看原讨论 ↗</Link>
        {r.draft && <Link to={slack(r, true)}>查看已有译稿 ↗</Link>}
        {r.projects.map((p) => (
          <Link key={p} to={'/workbench?p=' + p}>
            查看关联项目 ↗
          </Link>
        ))}
      </div>
      <p>
        {r.reason}
        {r.due ? ' · ' + r.due.label : ''}
      </p>
      {r.hold ? (
        <div className="hold-message">暂停或取消提示。核对后只会收起提醒，不会解除项目暂停。</div>
      ) : (
        <>
          {r.articles.map((a, i) => (
            <div key={a.url} className="article-plan">
              <span>{a.label}</span>
              {a.project ? (
                <Link to={'/articles/' + a.project}>查看文章 ↗</Link>
              ) : (
                <button disabled={busy} onClick={() => void run([{ ...command(r, 'article'), article: i }])}>
                  导入并交给 Codex 翻译
                </button>
              )}
            </div>
          ))}
          {r.kind === 'media' && <Production {...{ r, items, board, run, busy }} />}
          {canTranslate(r) && (
            <button disabled={busy} className="primary" onClick={() => void run([command(r, 'post')])}>
              提取原帖并翻译
            </button>
          )}
          {r.kind !== 'media' && (
            <Link className="alt-link" to={slack(r, true)}>
              打开帖子编辑器 ↗
            </Link>
          )}
        </>
      )}
      <div className="buttons intake-foot">
        <button disabled={busy} onClick={() => void run([command(r, 'seen')])}>
          已核对
        </button>
        <button disabled={busy} onClick={() => void run([command(r, 'ignore')])}>
          忽略此版本
        </button>
      </div>
    </>
  );
}

export function Intake({ board, filter }: { board?: Board; filter: (s: string) => void }) {
  const client = useQueryClient();
  const [tab, choose] = useState<Tab>('待确认');
  const [limit, more] = useState(3);
  const [modal, show] = useState<Item | 'prefs' | 'batch' | Job | null>(null);
  const [busy, wait] = useState(false);
  const [selected, select] = useState<string[]>([]);
  const [scope, focus] = useState('');
  const query = useQuery({
    queryKey: ['leaf-intake'],
    queryFn: () => apiClient.get<Result>(path, { retry: false }),
    refetchInterval: (q) => (q.state.data?.scanning || q.state.data?.jobs?.some(running) ? 10000 : 45000),
    retry: false,
  });
  const data = query.data;
  async function update(action: () => Promise<unknown>, success: string) {
    wait(true);
    try {
      await action();
      show(null);
      select([]);
      toast.success(success);
      await client.invalidateQueries({ queryKey: ['leaf-intake'] });
      return true;
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '保存失败');
      return false;
    } finally {
      wait(false);
    }
  }
  const run: Execute = async (list) => {
    const dispatch = list.some((c) => ['article', 'media', 'post', 'retry'].includes(c.op));
    const ok = await update(
      () => apiClient.post(path + '/decide', list, { retry: false }),
      dispatch ? '已加入派发队列' : '已更新收件箱',
    );
    if (ok) {
      choose(dispatch ? '派发中' : '待确认');
      more(3);
      focus('');
    }
    return ok;
  };
  const saveSetting = (key: keyof Auto, value: boolean) =>
    update(
      () => apiClient.put('/slack-inbox/settings', { [key]: value }, { retry: false }),
      'Slack 自动翻译设置已保存',
    );
  if (!data?.items || !data?.summary)
    return (
      <div className="intake load-note">
        {query.isError ? 'AI 收件箱暂时不可用，仍可使用下方清单。' : '正在整理频道讨论…'}
        {query.isError && <button onClick={() => void query.refetch()}>重试</button>}
      </div>
    );
  const items = data.items.filter((r) => !r.quiet),
    rest = data.items.filter((r) => r.quiet),
    jobs = data.jobs.filter(running),
    done = data.jobs.filter((j) => j.state === 'done'),
    ignored = data.jobs.filter((j) => j.state === 'ignored');
  const filterItems = (r: Item) =>
    !scope ||
    (scope === '紧急'
      ? r.hold || !!r.due
      : scope === '帖子'
        ? canTranslate(r)
        : scope === '音视频'
          ? r.kind === 'media'
          : r.articles.length > 0);
  const candidates = items.filter(canTranslate);
  const visible: (Item | Job)[] =
    tab === '待确认'
      ? items.filter(filterItems)
      : tab === '派发中'
        ? jobs
        : tab === '已处理'
          ? done
          : [...ignored, ...rest];
  const sm = data.summary;
  const switchTo = (t: Tab) => {
    choose(t);
    more(3);
    focus('');
  };
  const counts = [items.length, jobs.length, done.length, rest.length + ignored.length];
  const batch = candidates.filter((r) => selected.includes(r.sig));
  return (
    <section className="intake" aria-label="AI 收件箱">
      <div className="in-head">
        <h2>
          <Inbox size={19} />
          AI 收件箱
        </h2>
        <div className="in-controls">
          <small>
            {data.scanning ? '整理中…' : data.checked ? moment(data.checked) + ' 更新' : '等待首次同步'}
          </small>
          <button
            aria-label="刷新收件箱"
            title="检查最新讨论"
            disabled={busy || data.scanning}
            onClick={() =>
              void update(() => apiClient.post(path + '/refresh', {}, { retry: false }), '已请求更新')
            }
          >
            <RefreshCw size={15} />
          </button>
          <button aria-label="收件箱设置" title="收件箱设置" onClick={() => show('prefs')}>
            <Settings2 size={17} />
          </button>
        </div>
      </div>
      <div className="in-summary">
        <div>
          <strong>今日摘要</strong>
          <span>
            新增 {sm.new} · 已处理 {sm.done}
          </span>
        </div>
        <div>
          <button
            onClick={() => {
              switchTo('待确认');
              focus('紧急');
            }}
          >
            <CalendarClock size={14} />
            临期 {sm.due} · 暂停 {sm.holds}
          </button>
          <button onClick={() => filter('待审核')}>
            查看待审核 <ChevronRight size={14} />
          </button>
        </div>
      </div>
      {(data.warning || sm.errors > 0) && (
        <div className="in-alert">
          {data.warning}{' '}
          {sm.errors > 0 && (
            <button onClick={() => switchTo('派发中')}>{sm.errors} 条派发异常，去处理 ↗</button>
          )}
        </div>
      )}
      <div className="in-tabs">
        {order.map((t, i) => (
          <button key={t} aria-pressed={tab === t} onClick={() => switchTo(t)}>
            {t} <b>{counts[i]}</b>
          </button>
        ))}
      </div>
      {tab === '待确认' && (
        <div className="in-filters">
          <div>
            {['', '帖子', '文章', '音视频', '紧急'].map((s) => (
              <button
                aria-pressed={scope === s}
                key={s}
                onClick={() => {
                  focus(s);
                  more(3);
                }}
              >
                {s || '全部'}
              </button>
            ))}
          </div>
          {candidates.length > 0 && (
            <button className="in-batch" onClick={() => show('batch')}>
              批量翻译帖子
            </button>
          )}
        </div>
      )}
      {visible.slice(0, limit).map((r) => {
        if ('state' in r)
          return (
            <button className="in-row" key={r.id} onClick={() => show(r)}>
              <span className="in-type" data-urgent={r.state === 'failed'}>
                <Check size={16} />
              </span>
              <span>
                <strong>{r.title}</strong>
                <small>
                  {r.message} · {moment(r.updated)}
                </small>
              </span>
              <em>
                {stateNames[r.state]} <ChevronRight size={14} />
              </em>
            </button>
          );
        const Icon = r.hold
          ? CirclePause
          : r.kind === 'media'
            ? Clapperboard
            : r.kind === 'article'
              ? FileText
              : MessageSquareText;
        return (
          <button className="in-row" key={r.id} onClick={() => show(r)}>
            <span className="in-type" data-urgent={r.hold}>
              <Icon size={16} />
            </span>
            <span>
              <strong>{r.title}</strong>
              <small>
                {r.due?.label || r.reason} · #{r.name} · {moment(r.at)}
              </small>
            </span>
            <em>
              {r.hold
                ? '核对暂停'
                : r.kind === 'media'
                  ? '选制作方案'
                  : r.edited
                    ? '查看更新'
                    : canTranslate(r)
                      ? '确认翻译'
                      : '查看建议'}
              <ChevronRight size={14} />
            </em>
          </button>
        );
      })}
      {!visible.length && <p className="in-empty">{!data.checked ? '首次同步中…' : '这里暂时没有事项'}</p>}
      {visible.length > 3 && (
        <button className="in-more" onClick={() => more(limit >= visible.length ? 3 : limit + 10)}>
          {limit >= visible.length ? '收起' : '继续查看 · 剩余 ' + (visible.length - limit)}
          <ChevronDown size={14} />
        </button>
      )}
      <Dialog.Root
        open={!!modal}
        onOpenChange={(v) => {
          if (!v && !busy) {
            show(null);
            select([]);
          }
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="leaf-shade" />
          <Dialog.Content className="leaf leaf-dialog intake-pop" aria-describedby={undefined}>
            <div className="line picker-head">
              <Dialog.Title>
                {modal === 'prefs'
                  ? '收件箱设置'
                  : modal === 'batch'
                    ? '批量翻译帖子'
                    : modal && 'state' in modal
                      ? '派发记录'
                      : '核对工作建议'}
              </Dialog.Title>
              <Dialog.Close disabled={busy} aria-label="关闭窗口">
                <X size={16} />
              </Dialog.Close>
            </div>
            {modal === 'prefs' ? (
              <>
                <h3>增量检查</h3>
                <p>
                  每 10 分钟检查有权限的频道，排除私信。近 14 天最多 3,000 条消息，本次对应 {data.total}{' '}
                  个讨论。AI 分批分析工作相关的片段，其余显示规则建议。临期包含已过期及未来 24 小时内的排期。
                </p>
                <h3>沿用 Slack 自动翻译设置</h3>
                <p>修改后也会影响 Slack 页。开启后，符合原有规则且没有译稿的近期帖子可能自动开始翻译。</p>
                {(['auto_translate_mentions', 'auto_translate_repost'] as const).map((k) => (
                  <label key={k}>
                    <input
                      type="checkbox"
                      checked={data.settings[k]}
                      disabled={busy}
                      onChange={(e) => void saveSetting(k, e.target.checked)}
                    />
                    {k === 'auto_translate_mentions'
                      ? '自动翻译直接 @ 我的帖子'
                      : '自动翻译已配置搬运频道的新帖'}
                  </label>
                ))}
                <p>文章、音视频和文案制作需确认。发布与交付仍由你操作。</p>
              </>
            ) : modal === 'batch' ? (
              <>
                <p>选择要翻译的原帖，每批最多 10 条。已有译稿会直接打开。不会发送消息。</p>
                {candidates.map((r) => (
                  <label className="batch-item" key={r.id}>
                    <input
                      type="checkbox"
                      checked={selected.includes(r.sig)}
                      disabled={!selected.includes(r.sig) && selected.length >= 10}
                      onChange={() =>
                        select(
                          selected.includes(r.sig)
                            ? selected.filter((k) => k !== r.sig)
                            : [...selected, r.sig],
                        )
                      }
                    />
                    <span>
                      {r.title}
                      <small>{r.quote}</small>
                    </span>
                  </label>
                ))}
                <button
                  className="primary"
                  disabled={busy || !batch.length}
                  onClick={() => void run(batch.map((r) => command(r, 'post')))}
                >
                  确认翻译 {batch.length} 条
                </button>
              </>
            ) : modal && 'state' in modal ? (
              <>
                <h3>{modal.title}</h3>
                <p>
                  {stateNames[modal.state]} · {modal.message}
                </p>
                <div className="buttons">
                  <Link to={jobLink(modal)}>打开工作内容 ↗</Link>
                  {modal.run && <Link to={'/skills?run=' + modal.run}>查看 Agent ↗</Link>}
                  {Object.values(modal.clip_projects || {}).map((p, i) => (
                    <Link key={p} to={'/media?p=' + p}>
                      短片 {i + 1} ↗
                    </Link>
                  ))}
                </div>
                {Object.entries(modal.texts ?? {}).map(([k, t]) => (
                  <div key={k}>
                    <h3>{k === 'wechat' ? '公众号文章草稿' : '社交媒体文案'}</h3>
                    <textarea readOnly rows={8} value={t} />
                    <button
                      onClick={() =>
                        void navigator.clipboard.writeText(t).then(
                          () => toast.success('已复制'),
                          () => toast.error('请手动复制'),
                        )
                      }
                    >
                      复制
                    </button>
                  </div>
                ))}
                <div className="buttons">
                  {modal.state === 'failed' && (
                    <button disabled={busy} onClick={() => void run([command(modal, 'retry')])}>
                      核对后重试
                    </button>
                  )}
                  {running(modal) && modal.state !== 'failed' ? (
                    <button
                      disabled={busy || modal.state === 'running'}
                      onClick={() => void run([command(modal, 'stop')])}
                    >
                      仅停止后续派发
                    </button>
                  ) : (
                    <button disabled={busy} onClick={() => void run([command(modal, 'restore')])}>
                      恢复待办
                    </button>
                  )}
                </div>
              </>
            ) : (
              modal && <Detail r={modal} items={data.items} board={board} run={run} busy={busy} />
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </section>
  );
}
