import { useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { ListChecks, ChevronDown, ArrowUpRight } from 'lucide-react';
import { apiClient } from '@/shared/api/client';
import { slackInboxApi } from '../slack/inbox/api';
import { draftsApi } from '../post/drafts';
import { list, change, states, type Asset, type Project } from './api';
import { Editor } from './Editor';
import './leaf.css';

function label(p: Project) {
  const job = p.jobs.at(-1);
  if (p.hold) return '暂停发布';
  if (p.correction) return '检查是否需要更正';
  if (p.attention) return p.attention.flag;
  if (job && job.state !== 'done') return states[job.state];
  if (p.jobs.some((j) => j.stale)) return '有版本需更新';
  if (job?.files.length) return '可取用';
  return p.reviewed ? '已校对' : p.rows.length ? '待校对' : '待制作';
}
export default function Leaf() {
  const [params, set] = useSearchParams();
  const media = useLocation().pathname === '/media';
  const [filter, filterBy] = useState('全部');
  const [busy, wait] = useState(false);
  const client = useQueryClient();
  const board = useQuery({ queryKey: ['leaf'], queryFn: list, refetchInterval: 5000 });
  const drafts = useQuery({
    queryKey: ['leaf-drafts'],
    queryFn: () => draftsApi.list('', 'slack', 'no'),
    enabled: !media,
    staleTime: 60000,
  });
  const projects = Object.values(board.data?.projects ?? {}).sort(
    (a, b) => Number(!!b.hold) - Number(!!a.hold) || b.updated - a.updated,
  );
  const visible = projects.filter(
    (p) =>
      (!media && filter === '全部') ||
      (media || filter === '音视频' ? p.assets.length > 0 : p.assets.length === 0),
  );
  const id = params.get('p');
  const current = visible.find((p) => p.id === id) ?? visible[0];
  const picking = params.has('channel') || params.has('pick');
  const select = (p: string) => {
    filterBy('全部');
    set({ p });
  };
  const edit = async (payload: object) => {
    wait(true);
    try {
      const res = await change(payload);
      await client.invalidateQueries({ queryKey: ['leaf'] });
      if (picking || res.project !== current?.id) select(res.project);
      toast.success(res.job ? '已记录，后台继续处理' : '已保存');
      return true;
    } catch (e) {
      toast.error(e instanceof Error ? e.message : '未能保存');
      return false;
    } finally {
      wait(false);
    }
  };
  const pending =
    drafts.data?.items.filter(
      (d) =>
        d.slack &&
        !projects.some((p) => p.threads.some(([c, t]) => c === d.slack?.channel_id && t === d.slack.thread_ts)),
    ) ?? [];
  return (
    <div className={'leaf ' + (id ? 'opened' : '')}>
      <div className="leaf-top">
        <span>
          <ListChecks size={18} /> {media ? '音视频' : '中文内容工作台'}
        </span>
        <details>
          <summary>
            其他来源 <ChevronDown size={13} />
          </summary>
          <div className="card">
            {['本地导入', 'Google Drive', 'OneDrive / SharePoint', 'RSS'].map((n) => (
              <p key={n}>
                {n} <small>待接入</small>
              </p>
            ))}
          </div>
        </details>
        <button className="primary" onClick={() => set({ pick: '1' })}>
          从 Slack 选取
        </button>
      </div>
      <div className="leaf-main">
        <aside>
          <div className="line">
            <h2>{media ? '节目与视频' : '今日清单'}</h2>
            <small>{new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' })}</small>
          </div>
          {!media && (
            <div className="tabs">
              {['全部', '音视频', '图文'].map((f) => (
                <button
                  key={f}
                  aria-pressed={filter === f}
                  onClick={() => {
                    filterBy(f);
                    set({});
                  }}
                >
                  {f}
                </button>
              ))}
            </div>
          )}
          {board.isError && <p role="alert">工作台读取失败，正在重试</p>}
          {visible.map((p) => (
            <button
              key={p.id}
              className={'topic ' + (p.hold ? 'warn' : '')}
              aria-current={current?.id === p.id}
              onClick={() => select(p.id)}
            >
              <span className="line">
                <small>{p.assets.length ? '音视频' : '图文'} · Slack</small>
                <em>{label(p)}</em>
              </span>
              <strong>{p.title}</strong>
              {p.assets.map((id) => {
                const asset = board.data?.assets[id];
                return asset && asset.received > 0 && asset.state !== 'ready' ? (
                  <progress key={id} value={asset.received} max={asset.size || asset.received} />
                ) : null;
              })}
              <small>
                {p.assets.length} 份素材 · {p.rows.length} 句 {Object.keys(p.publications).join('、')}
                {Object.keys(p.publications).length ? '已发' : ''}
              </small>
            </button>
          ))}
          {!media &&
            filter !== '音视频' &&
            pending.map((d) => (
              <button
                className="topic"
                key={d.id}
                onClick={() =>
                  void edit({ op: 'collect', channel: d.slack!.channel_id, thread: d.slack!.thread_ts })
                }
              >
                <small>图文 · 待校对</small>
                <strong>{d.title}</strong>
                <small>加入工作台 ↗</small>
              </button>
            ))}
          {!board.isLoading && !visible.length && (
            <p className="empty">从 Slack 选一期节目或一条帖子，开始校对。</p>
          )}
          <Link to="/post">历史待核实 · 翻译记录 →</Link>
        </aside>
        <section className="detail">
          {id && (
            <button className="back" onClick={() => set({})}>
              ← 返回清单
            </button>
          )}
          {current && board.data ? (
            <Editor
              key={current.id}
              p={current}
              assets={board.data.assets}
              busy={busy}
              edit={edit}
              next={() => select(visible[(visible.indexOf(current) + 1) % visible.length].id)}
            />
          ) : (
            <div className="empty">
              <h2>从原帖开始</h2>
              <p>选取音视频和英文稿，校对一次，按需制作字幕、播客或片段。</p>
              <Link to="/slack">
                浏览 Slack <ArrowUpRight size={15} />
              </Link>
            </div>
          )}
        </section>
      </div>
      {picking && <Picker projects={projects} busy={busy} submit={edit} />}
    </div>
  );
}

function Picker({
  projects,
  busy,
  submit,
}: {
  projects: Project[];
  busy: boolean;
  submit: (x: object) => Promise<boolean>;
}) {
  const [params, set] = useSearchParams();
  const channel = params.get('channel') ?? '';
  const thread = params.get('thread') ?? '';
  const [project, choose] = useState(params.get('p') ?? '');
  const [q, search] = useState('');
  const activity = useQuery({ queryKey: ['leaf-activity'], queryFn: slackInboxApi.activity, enabled: !thread });
  const sources = useQuery({
    queryKey: ['leaf-sources', channel, thread],
    enabled: !!thread,
    queryFn: () =>
      apiClient.get<{ items: Asset[] }>(
        '/leaf/sources/slack/' + encodeURIComponent(channel) + '/' + encodeURIComponent(thread),
      ),
  });
  const add = (a?: Asset) =>
    submit({ op: project ? 'link' : 'collect', project, channel, thread, target: a?.target, version: a?.version });
  return (
    <div className="leaf-layer">
      <div role="dialog" aria-label="从 Slack 选取" className="card">
        <div className="line">
          <h2>从 Slack 选取</h2>
          <button onClick={() => set(params.get('p') ? { p: params.get('p')! } : {})}>关闭</button>
        </div>
        {thread ? (
          <>
            <select aria-label="关联已有项目" value={project} onChange={(e) => choose(e.target.value)}>
              <option value="">只登记 · 单独建项目或打开已有记录</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  关联已有项目 · {p.title}
                </option>
              ))}
            </select>
            <p>关联后会取回附件并核对时间差。仅登记不会启动制作。</p>
            {sources.data?.items
              .filter((i) => i.file_id)
              .map((a) => {
                const match = projects.find(
                  (p) => p.title.split('.')[0].toLowerCase() === a.label.split('.')[0].toLowerCase(),
                );
                return match ? (
                  <button key={a.target} onClick={() => choose(match.id)}>
                    同名候选 · {match.title}（待校时）
                  </button>
                ) : null;
              })}
            <button disabled={busy} onClick={() => void add()}>
              收取图文和讨论
            </button>
            {sources.isLoading && <p>正在核对原帖权限…</p>}
            {sources.error && <p role="alert">{sources.error.message}</p>}
            {sources.data?.items.map((a) => (
              <div className="line pick" key={a.target} aria-current={params.get('target') === a.target}>
                <span>
                  {a.label} <small>{a.size ? (a.size / 1048576).toFixed(1) + ' MiB' : ''}</small>
                </span>
                {a.kind === 'external' ? (
                  <a href={a.target} target="_blank" rel="noreferrer">
                    查看原址
                  </a>
                ) : (
                  <button disabled={busy} onClick={() => void add(a)}>
                    {project ? '确认关联' : '加入工作台'}
                  </button>
                )}
              </div>
            ))}
            <button onClick={() => set({ pick: '1' })}>← 另选讨论</button>
          </>
        ) : (
          <>
            <input type="search" placeholder="搜索频道或原帖" value={q} onChange={(e) => search(e.target.value)} />
            {activity.isLoading && <p>正在读取讨论…</p>}
            {activity.error && <p role="alert">{activity.error.message}</p>}
            {activity.data?.items
              .filter(
                (m) => m.thread_ts && (m.channel_name + m.root?.text).toLowerCase().includes(q.toLowerCase()),
              )
              .map((m) => (
                <button
                  className="topic"
                  key={m.channel_id + m.thread_ts}
                  onClick={() => set({ channel: m.channel_id, thread: m.thread_ts! })}
                >
                  <small>
                    #{m.channel_name} · {m.latest_time}
                  </small>
                  <strong>{m.root?.text || m.root?.files[0]?.name || '打开讨论'}</strong>
                </button>
              ))}
            <Link to="/slack">浏览所有频道 →</Link>
          </>
        )}
      </div>
    </div>
  );
}
