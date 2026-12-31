import { useState, useLayoutEffect } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { ArrowLeft, Slack } from 'lucide-react';
import * as Dialog from '@radix-ui/react-dialog';
import { Desk, SourcesMenu } from './Desk';
import { apiClient } from '@/shared/api/client';
import { slackInboxApi } from '../slack/inbox/api';
import { list, change, type Asset, type Project } from './api';
import { connections, searchFiles } from './picker';
import type { Incoming } from './queue';
import { Editor } from './Editor';
import './leaf.css';
import { isClassicDesk } from '@/components/layout/navItems';
import { ReviewDesk } from './review/ReviewDesk';
import { DeskReturn } from '@/components/layout/DeskLinks';
import { useDeskReturn } from '@/components/layout/deskLinksRoute';

export default function Leaf() {
  const [params] = useSearchParams();
  const { pathname } = useLocation();
  return pathname === '/media' || isClassicDesk(params) ? <ClassicDesk /> : <ReviewDesk />;
}

function useProjectParams() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const set = (next: Record<string, string>) => {
    const job = params.get('job');
    const sameProject = next.p && next.p === params.get('p');
    setParams(job && sameProject ? { job, ...next } : next, state?.fromDesk ? { replace: true, state } : undefined);
  };
  return [params, set] as const;
}

function ClassicDesk() {
  const [params, set] = useProjectParams();
  const { contextual } = useDeskReturn();
  const media = useLocation().pathname === '/media';
  const [busy, wait] = useState(false);
  const client = useQueryClient();
  const board = useQuery({ queryKey: ['leaf'], queryFn: list, refetchInterval: 5000 });
  const projects = Object.values(board.data?.projects ?? {}).sort(
    (a, b) => Number(!!b.hold) - Number(!!a.hold) || b.updated - a.updated,
  );
  const visible = projects.filter((p) => !media || p.assets.length);
  const id = params.get('p');
  useLayoutEffect(() => {
    document.querySelector('.leaf-shell main')?.scrollTo(0, 0);
  }, [media, id]);
  const current = projects.find((p) => p.id === id);
  const picking = params.has('channel') || params.has('pick');
  const select = (p: string) => set({ p });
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
  const nextIndex = visible.findIndex((p) => p.id === id) + 1;
  return (
    <>
      {!id && !media ? (
        <ReviewDesk />
      ) : !id ? (
        <Desk
          board={board.data}
          loading={board.isLoading}
          failed={board.isError}
          media
          busy={busy}
          collect={(channel, thread) => void edit({ op: 'collect', channel, thread })}
        />
      ) : (
        <div className="leaf opened">
          <header className="leaf-top">
            {contextual ? <DeskReturn className="return-home"><ArrowLeft size={16} />返回工作台</DeskReturn> :
            <button className="return-home" onClick={() => set({})}>
              <ArrowLeft size={16} />
              {media ? '音视频' : '工作台'}
            </button>}
            <SourcesMenu />
            <button className="primary" onClick={() => set({ pick: '1', p: id })}>
              <Slack size={16} />
              关联素材
            </button>
          </header>
          <section className="detail">
            {current && board.data ? (
              <Editor
                key={current.id}
                p={current}
                jobId={params.get('job')}
                assets={board.data.assets}
                deliveries={board.data.deliveries}
                busy={busy}
                edit={edit}
                next={!contextual && visible.length > 1 ? () => select(visible[nextIndex % visible.length].id) : undefined}
              />
            ) : (
              <div className="empty">
                {board.isLoading
                  ? '正在读取…'
                  : board.isError
                    ? '项目暂时不可用，请稍后重试'
                    : '找不到该项目'}{' '}
                <DeskReturn />
              </div>
            )}
          </section>
        </div>
      )}
      {picking && (
        <Picker
          key={params.get('thread') || 'choose'}
          projects={projects}
          assets={board.data?.assets ?? {}}
          busy={busy || !board.data}
          submit={edit}
        />
      )}
    </>
  );
}

function Picker({
  projects,
  assets,
  busy,
  submit,
}: {
  projects: Project[];
  assets: Record<string, Asset>;
  busy: boolean;
  submit: (x: object) => Promise<boolean>;
}) {
  const [params, set] = useProjectParams();
  const channel = params.get('channel') ?? '';
  const thread = params.get('thread') ?? '';
  const [project, choose] = useState(params.get('p') ?? '');
  const [q, search] = useState('');
  const activity = useQuery({
    queryKey: ['leaf-activity'],
    queryFn: slackInboxApi.activity,
    enabled: !thread,
  });
  const lookup = useQuery({
    queryKey: ['leaf-attachments'],
    enabled: !thread,
    staleTime: 30000,
    queryFn: () => apiClient.get<{ items: Incoming[] }>('/leaf/incoming?picker=true'),
  });
  const files = searchFiles(lookup.data?.items ?? [], q);
  const sources = useQuery({
    queryKey: ['leaf-sources', channel, thread],
    enabled: !!thread,
    queryFn: () =>
      apiClient.get<{ items: Asset[] }>(
        '/leaf/sources/slack/' + encodeURIComponent(channel) + '/' + encodeURIComponent(thread),
      ),
  });
  const close = () => set(params.get('p') ? { p: params.get('p')! } : {});
  const target = params.get('target');
  const version = params.get('version');
  const matches = (activity.data?.items ?? []).filter(
    (m) =>
      m.thread_ts &&
      [
        m.channel_name,
        m.root?.text,
        m.last?.text,
        ...(m.root?.files ?? []).map((f) => f.name),
        ...(m.last?.files ?? []).map((f) => f.name),
      ]
        .join(' ')
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );

  const add = (a?: Asset) =>
    submit({
      op: project ? 'link' : 'collect',
      project,
      channel,
      thread,
      target: a?.target,
      version: a?.version,
    });
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="leaf-shade" />
        <Dialog.Content aria-describedby={undefined} className="leaf leaf-dialog">
          <div className="line picker-head">
            <Dialog.Title>从 Slack 选取</Dialog.Title>
            <Dialog.Close disabled={busy}>关闭</Dialog.Close>
          </div>
          {thread ? (
            <>
              <label className="pick-label">保存到</label>
              <select aria-label="关联已有项目" value={project} onChange={(e) => choose(e.target.value)}>
                <option value="">新建项目，已有记录则打开</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    关联已有项目 · {p.title}
                  </option>
                ))}
              </select>
              <p className="pick-info">
                {project ? '关联附件后会取回素材并检查时间差。' : '仅登记素材，稍后可选择字幕或播客制作。'}
              </p>
              {!project && (
                <button disabled={busy} onClick={() => void add()}>
                  收取图文和讨论
                </button>
              )}
              {sources.isLoading && <p>正在核对原帖权限…</p>}
              {target && sources.data && !sources.data.items.some((a) => a.target === target) && (
                <p role="alert">原帖中未找到这份素材，请核对后重新选取。</p>
              )}
              {sources.error && <p role="alert">{sources.error.message}</p>}
              {sources.data?.items
                .slice()
                .sort((a, b) => Number(b.target === target) - Number(a.target === target))
                .map((a) => {
                  const related = connections(a, projects, assets, channel, thread);
                  const owner = related.find((v) => v.exact && (!project || v.p.id === project));
                  const changed = target === a.target && !!version && version !== a.version;
                  return (
                    <div className="line pick" key={a.target} aria-current={target === a.target}>
                      <span>
                        {a.label}{' '}
                        <small>
                          {a.size ? (a.size / 1048576).toFixed(1) + ' MiB' : ''}
                          {a.file_id ? ' · 版本 ' + a.version : ''}
                        </small>
                      </span>
                      {a.kind === 'external' ? (
                        <a href={a.target} target="_blank" rel="noreferrer">
                          查看原址
                        </a>
                      ) : changed ? (
                        <p role="alert">原帖版本已变，请核对后从讨论中重新选取。</p>
                      ) : owner ? (
                        <Link
                          className="existing-link"
                          to={(owner.p.assets.length ? '/media' : '/workbench') + '?p=' + owner.p.id}
                        >
                          打开已有项目 ↗
                        </Link>
                      ) : (
                        <button className="primary" disabled={busy} onClick={() => void add(a)}>
                          {project ? '确认关联' : '加入工作台'}
                        </button>
                      )}
                      {related.length > 0 && (
                        <div className="related">
                          {related.map(({ p, exact, reason }) => (
                            <div key={p.id}>
                              {exact ? (
                                <Link to={'/media?p=' + p.id}>
                                  {reason} · {p.title} ↗
                                </Link>
                              ) : (
                                <button
                                  disabled={busy || changed}
                                  aria-pressed={project === p.id}
                                  onClick={() => choose(p.id)}
                                >
                                  {reason} · {p.title}
                                  {project === p.id ? ' · 已选中' : ' · 选为目标'}
                                </button>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              <button onClick={() => set({ pick: '1', ...(project ? { p: project } : {}) })}>
                ← 另选讨论
              </button>
            </>
          ) : (
            <>
              <input
                type="search"
                placeholder="搜索频道、原帖或附件"
                value={q}
                onChange={(e) => search(e.target.value)}
              />
              {lookup.isLoading && q && <p>正在查找回复附件…</p>}
              {lookup.isError && <p role="alert">回复附件暂时无法检索，仍可从讨论中选取。</p>}
              {files.length > 0 && (
                <>
                  <h3>素材与附件 · {files.length}</h3>
                  {files.map((f) => (
                    <button
                      className="topic file-result"
                      key={JSON.stringify([f.channel, f.thread, f.target, f.version])}
                      onClick={() =>
                        set({
                          channel: f.channel,
                          thread: f.thread,
                          target: f.target,
                          ...(f.target !== f.version ? { version: f.version } : {}),
                          ...(project ? { p: project } : {}),
                        })
                      }
                    >
                      <small>
                        #{f.name} · {new Date(f.at * 1000).toLocaleString('zh-CN')}
                      </small>
                      <strong>{f.label}</strong>
                    </button>
                  ))}
                </>
              )}
              {q && matches.length > 0 && <h3>相关讨论 · {matches.length}</h3>}
              {activity.isLoading && <p>正在读取讨论…</p>}
              {activity.error && <p role="alert">{activity.error.message}</p>}
              {activity.data && !matches.length && !lookup.isLoading && !files.length && (
                <p>没有匹配的讨论</p>
              )}
              {matches.map((m) => (
                <button
                  className="topic"
                  key={m.channel_id + m.thread_ts}
                  onClick={() =>
                    set({ channel: m.channel_id, thread: m.thread_ts!, ...(project ? { p: project } : {}) })
                  }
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
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
