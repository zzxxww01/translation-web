import { useState, useRef, useCallback, useEffect } from 'react';
import { Link, useBeforeUnload, useBlocker, useLocation, useSearchParams } from 'react-router-dom';
import { DeskReturn } from '@/components/layout/DeskLinks';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowUpRight,
  ChevronLeft,
  Copy,
  Check,
  FileUp,
  MessageSquare,
  PencilLine,
  RefreshCw,
} from 'lucide-react';
import { toast } from 'sonner';
import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import { boardKey, CopyFailure, writeValidated, type MonthlySummary } from './api';
import './monthly.css';

type Fields = Record<string, string | number | null>;
export type Report = MonthlySummary & {
  today: string;
  months: string[];
  sent: string[];
  reported?: string;
  version: string;
  current: string;
  dm: string;
  slackUrl?: string;
  rolling?: boolean;
  values: Fields;
  base: Record<string, number>;
  priorDate?: string;
  priorTs?: string;
  manual: string[];
  body: string;
  quick: string;
  exportError: boolean;
  export?: {
    values: Fields; count: number; url: string;
    sources?: Record<string, { count: number; date: string; url: string }>;
  };
  events: { line: string; url: string; date: string; platform: string }[];
};

const query = '/review/monthly/report';
const monthTitle = (m: string) => m.slice(0, 4) + ' 年 ' + Number(m.slice(5)) + ' 月';
const date = (d: string) => Number(d.slice(5, 7)) + ' 月 ' + Number(d.slice(8, 10)) + ' 日';
const count = (value: number) => value.toLocaleString('en-US');
const channels = [
  { key: 'x', label: '小红书', title: '热门笔记', reach: 'Views', unit: '观看', optional: { Saves: '收藏' } },
  { key: 'w', label: '公众号', title: '热门文章', reach: 'Reads', unit: '阅读', optional: {} },
] as const;
const extra = { Likes: '点赞', Shares: '分享', Comments: '评论', Follows: '单篇涨粉' };
const discard = () => window.confirm('还有未保存的月报修改，确定离开？');

async function jpeg(file: File) {
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 16_000_000)
    throw new Error('请选择 16 MB 以内的 JPG、PNG 或 WebP 截图');
  const image = await createImageBitmap(file);
  try {
    const canvas = document.createElement('canvas');
    const ratio = Math.min(1, 2048 / Math.max(image.width, image.height));
    canvas.width = Math.max(Math.round(image.width * ratio), 1);
    canvas.height = Math.max(Math.round(image.height * ratio), 1);
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('无法读取截图');
    ctx.fillStyle = 'white';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.91);
  } finally {
    image.close();
  }
}

export function Monthly() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const period = params.get('month');
  const key = ['month', period];
  const client = useQueryClient();
  const [dirty, mark] = useState(false);
  const result = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      apiClient.get<Report>(query + (period ? '?period=' + encodeURIComponent(period) : ''), {
        signal,
        retry: false,
      }),
    retry: false,
    gcTime: 0,
    refetchInterval: dirty ? false : 60000,
    refetchOnWindowFocus: !dirty,
    refetchOnReconnect: !dirty,
  });
  const blocker = useBlocker(
    useCallback(() => {
      if (!dirty) return false;
      if (!discard()) return true;
      mark(false);
      return false;
    }, [dirty]),
  );
  useEffect(() => {
    if (blocker.state === 'blocked') blocker.reset();
  }, [blocker]);
  useBeforeUnload(
    useCallback(
      (e) => {
        if (dirty) {
          e.preventDefault();
          e.returnValue = true;
        }
      },
      [dirty],
    ),
  );
  const item = result.data;
  const switchTo = (month: string) => {
    if (!month) return;
    setParams({ report: 'monthly', month }, { replace: true, state });
  };
  return (
    <main className="monthly">
      <div className="mn-shell">
        <nav className="mn-nav">
          <DeskReturn>
            <ChevronLeft />
            返回工作台
          </DeskReturn>
          {item && (
            <div>
              <select aria-label="查看月份" value={item.period} onChange={(e) => switchTo(e.target.value)}>
                {item.months.map((m) => (
                  <option value={m} key={m}>
                    {monthTitle(m)}
                    {item.sent.includes(m) ? ' · 已发送' : ''}
                  </option>
                ))}
              </select>
              <Link to={'/slack?c=' + item.dm} target="_blank" rel="noreferrer">
                <MessageSquare />
                Michelle
                <ArrowUpRight />
              </Link>
            </div>
          )}
        </nav>
        {item?.rolling && <p className="mn-rolling">这期采用发送前 30 天的统计，按上月归档。</p>}
        {result.isError && (
          <div role="alert" className="mn-alert">
            月报暂时无法更新。请检查当前 Slack 账号和连接。
            <button onClick={() => void result.refetch()}>重试</button>
          </div>
        )}
        {item ? (
          <Edition
            key={item.period + item.version}
            data={item}
            mark={mark}
            refreshing={result.isFetching}
            refresh={() => {
              mark(false);
              void result.refetch();
            }}
            onSaved={(next) => {
              mark(false);
              client.setQueryData(key, next);
              void client.invalidateQueries({ queryKey: boardKey });
            }}
          />
        ) : (
          !result.isError && <p>正在汇总已同步的月报数据…</p>
        )}
      </div>
    </main>
  );
}

function Edition({
  data,
  mark,
  refreshing,
  refresh,
  onSaved,
}: {
  data: Report;
  mark: (d: boolean) => void;
  refreshing: boolean;
  refresh: () => void;
  onSaved: (d: Report) => void;
}) {
  const [changes, setChanges] = useState<Fields>({});
  const [raw, setRaw] = useState('');
  const [error, warn] = useState('');
  const [busy, wait] = useState('');
  const [copied, setCopied] = useState('');
  const [tweak, edit] = useState<string | null>(null);
  const upload = useRef<HTMLInputElement>(null);
  const dataPanel = useRef<HTMLDivElement>(null);
  const location = useLocation();
  const startAtData = new URLSearchParams(location.search).get('focus') === 'data';
  useEffect(() => {
    if (startAtData) {
      dataPanel.current?.scrollIntoView?.({ block: 'start' });
      dataPanel.current?.querySelector<HTMLButtonElement>('.mn-import button')?.focus({ preventScroll: true });
    }
  }, [startAtData]);
  const delivered = data.status === 'sent';
  const full = data.status === 'ready' || delivered;
  const title = delivered ? '已发送' : full ? '待审核' : data.status === 'due' ? '待补数据' : '汇总中';
  const values = { ...data.values, ...changes };
  const modified = Object.keys(changes).length > 0;
  const disabled = Boolean(busy) || refreshing;
  const ids = { period: data.period, version: data.version };
  const body = tweak ?? data.body;
  const paste = copied && !delivered && data.slackUrl &&
    /^https:\/\/(?:[a-z0-9-]+\.)+slack\.com\/archives\/D[A-Z0-9]+$/i.test(data.slackUrl) && (
      <a className="mn-paste" href={data.slackUrl} target="_blank" rel="noreferrer">
        前往 Michelle 的私信粘贴 <ArrowUpRight />
      </a>
    );
  const hasEdit = tweak !== null && tweak !== data.body;
  function patch(edits: Fields) {
    setCopied('');
    const merged = { ...changes };
    for (const c of channels) {
      if (edits[c.key + 'Title'] !== undefined && values[c.key + 'Title'] !== edits[c.key + 'Title']) {
        for (const key of [c.reach, ...Object.keys({ ...extra, ...c.optional })]) {
          const field = c.key + key;
          if (!(field in edits) && values[field] != null && (!(field in merged) || Object.keys(edits).length > 1))
            merged[field] = null;
        }
      }
    }
    setChanges({ ...merged, ...edits });
    warn('');
    mark(true);
  }
  async function parse(files: File[] = []) {
    if (disabled || (!files.length && !raw.trim())) return;
    if (files.some(f => /\.(csv|xlsx)$/i.test(f.name))) {
      if (modified || hasEdit || raw.trim()) return warn('请先保存正在编辑的内容');
      if (files.length !== 1 || files[0].size > 2000000) return warn('每次导入一张 2 MB 以内的 CSV 或 XLSX 表格');
      wait('read');
      mark(true);
      warn('');
      try {
        const file = files[0];
        const payload = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onerror = () => reject(new Error('读取失败'));
          reader.onload = () => resolve(String(reader.result).split(',')[1]);
          reader.readAsDataURL(file);
        });
        const next = await apiClient.post<Report>('/review/monthly/import',
          { ...ids, name: file.name, payload }, { retry: false });
        onSaved(next);
        toast.success('已核对导出表并更新月报，手填数据已保留');
      } catch (e) {
        warn(e instanceof ApiErrorWrapper && e.status === 409
          ? '数据已更新，请刷新月报后重试'
          : '未读到对应月份的明细，请检查列名，并在文件名中注明小红书或公众号');
      } finally {
        mark(false);
        wait('');
      }
      return;
    }
    if (files.length > 4) {
      warn('每次最多识别 4 张截图');
      return;
    }
    wait('read');
    mark(true);
    warn('');
    try {
      const images = await Promise.all(files.map(jpeg));
      if (images.join('').length > 8000000) throw new Error('请减少截图数量，分批识别');
      const fields = await apiClient.post<Fields>(
        '/review/monthly/preview',
        { ...ids, text: raw, images },
        { retry: false, timeout: 105000 },
      );
      patch(fields);
      setRaw('');
      toast.success('已填入识别结果，保存后更新英文稿');
    } catch (e) {
      warn(e instanceof Error ? e.message : '识别失败，请重新选择截图');
      mark(modified || !!raw || hasEdit);
    } finally {
      wait('');
    }
  }
  async function save() {
    if (!modified || disabled) return;
    if (hasEdit && !window.confirm('更新数据会重新生成英文稿。要放弃当前的临时文字调整吗？')) return;
    wait('save');
    warn('');
    try {
      const next = await apiClient.post<Report>(query, { ...ids, changes }, { retry: false });
      onSaved(next);
      setChanges({});
      edit(null);
      setRaw('');
      toast.success('数据已保存，英文稿已更新');
    } catch (e) {
      warn(
        e instanceof ApiErrorWrapper && e.status === 409
          ? '来源已变化，请刷新后再核对。'
          : '保存失败，请核对数据后重试。',
      );
    } finally {
      wait('');
    }
  }
  async function copy(text: string, kind: string) {
    if (!text.trim() || modified || busy) return;
    wait(kind);
    setCopied('');
    warn('');
    try {
      const latest = apiClient.get<Report>(query + '?period=' + encodeURIComponent(data.period), { retry: false })
        .then(current => {
          if (data.version !== current.version || data.period !== current.period || data.dm !== current.dm ||
              data.body !== current.body || data.quick !== current.quick) throw new Error();
        });
      await writeValidated(text, latest);
      setCopied(kind);
      toast.success('已复制，未发送到 Slack');
    } catch (e) {
      const message = e instanceof CopyFailure ? '浏览器无法复制，请选中文字手动复制。'
        : '无法确认当前月报是最新版，请刷新数据后重新审核。';
      warn(message);
      toast.error(message);
    } finally {
      wait('');
    }
  }
  function field(key: string, label: string, placeholder = '', wide = false) {
    const text = key.endsWith('Title') || key === 'plan' || key === 'improvement';
    if (text)
      return (
        <label key={key} className="mn-wide">
          <span>{label}</span>
          <textarea
            aria-label={label}
            value={String(values[key] ?? '')}
            rows={2}
            disabled={!!busy}
            maxLength={320}
            placeholder={placeholder}
            data-edited={key in changes}
            onChange={(e) => patch({ [key]: e.target.value.replace(/[\r\n]+/g, ' ') || null })}
          />
        </label>
      );
    return (
      <label key={key} className={wide ? 'mn-wide' : ''}>
        <span>{label}</span>
        <input
          aria-label={label}
          type="text"
          inputMode={text ? 'text' : 'numeric'}
          value={String(values[key] ?? '')}
          placeholder={placeholder || '—'}
          maxLength={text ? 320 : 14}
          data-edited={key in changes}
          disabled={!!busy}
          onChange={(e) => patch({ [key]: e.target.value || null })}
        />
      </label>
    );
  }
  return (
    <>
      <header className="mn-header">
        <div>
          <h1>{Number(data.period.slice(5))} 月社媒月报</h1>
          <span data-state={data.status}>{title}</span>
        </div>
        <p>
          {delivered && data.reported
            ? date(data.reported) + ' 已在 Slack 发送'
            : date(data.due) + ' 交付 · 北京时间'}
          {' · '}Michelle
        </p>
      </header>
      <div className="mn-page">
        <div className="mn-primary">
          <section className="mn-letter">
            <header>
              <h2>{delivered ? '已发原文' : full ? '英文月报' : '英文进展稿'}</h2>
              <div>
                {!delivered && body && (
                  <button
                    className="mn-flat"
                    onClick={() => {
                      if (tweak === null) edit(data.body);
                      else {
                        edit(null);
                        mark(modified || !!raw);
                      }
                      setCopied('');
                    }}
                  >
                    <PencilLine />
                    {tweak === null ? '微调' : '恢复原稿'}
                  </button>
                )}
                <button
                  className="mn-action"
                  disabled={!body.trim() || modified || !!busy}
                  onClick={() => void copy(body, 'report')}
                >
                  {copied === 'report' ? <Check /> : <Copy />}
                  {copied === 'report' ? '已复制' : full ? '复制月报' : '复制进展'}
                </button>
              </div>
            </header>
            {!full && (
              <aside>
                {data.missing.length
                  ? '还缺' + data.missing.join('、') + '。'
                  : '本月尚未结束，当前数据仅供进展汇报。'}
                <button onClick={() => dataPanel.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })}>
                  补充平台数据
                </button>
              </aside>
            )}
            {modified && <p className="mn-alert">保存平台数据后，英文稿和简报会一起更新。</p>}
            {tweak !== null ? (
              <>
                <textarea
                  className="mn-edit"
                  aria-label="临时调整英文稿"
                  rows={17}
                  value={tweak}
                  onChange={(e) => {
                    edit(e.target.value);
                    setCopied('');
                    mark(true);
                  }}
                />
                <small>微调仅用于本次复制，不会改写原始数据。</small>
              </>
            ) : (
              <div className="mn-body" lang="en">
                {data.body ? (
                  data.body.split('\n\n').map((block, i) => (
                    <p key={i}>
                      {block
                        .replaceAll('*', '')
                        .split('\n')
                        .map((line, n) => {
                          const [k, ...rest] = line.split(':');
                          return (
                            <span key={n}>
                              {rest.length && line.startsWith('•') ? (
                                <>
                                  <b>{k}:</b>
                                  {rest.join(':')}
                                </>
                              ) : (
                                line
                              )}
                            </span>
                          );
                        })}
                    </p>
                  ))
                ) : (
                  <div className="mn-empty">
                    本月还没有可核实的数据。粘贴平台统计或上传截图后，这里会生成英文稿。
                  </div>
                )}
              </div>
            )}
            <footer>{copied === 'report' && paste}仅复制到剪贴板。同步到你发出的正式月报后，自动归档。</footer>
          </section>
          {data.quick && (
            <section className="mn-quick">
              <header>
                <h2>粉丝简报</h2>
                <button
                  className="mn-flat"
                  disabled={modified || !!busy}
                  onClick={() => void copy(data.quick, 'quick')}
                >
                  {copied === 'quick' ? <Check /> : <Copy />}
                  {copied === 'quick' ? '已复制' : '复制简报'}
                </button>
              </header>
              <p>{data.quick}</p>
              {copied === 'quick' && paste}
            </section>
          )}
          {!!data.events.length && (
            <section className="mn-events">
              <h2>发布记录</h2>
              {data.events.map((e) => (
                <a key={e.url + e.platform} href={e.url} target="_blank" rel="noreferrer">
                  <time>{date(e.date)}</time>
                  {e.platform === 'x' ? '小红书' : '公众号'} · 查看原讨论
                  <ArrowUpRight />
                </a>
              ))}
            </section>
          )}
        </div>
        <div className="mn-side" ref={dataPanel}>
          {error && !modified && (
            <div role="alert" className="mn-alert">
              {error}
            </div>
          )}
          <section className="mn-data">
            <header>
              <h2>{delivered ? '当期粉丝数' : '平台数据'}</h2>
              {!delivered && (
                <button
                  className="mn-flat"
                  disabled={disabled}
                  onClick={() => {
                    if ((modified || hasEdit || raw) && !discard()) return;
                    setChanges({});
                    edit(null);
                    setRaw('');
                    warn('');
                    refresh();
                  }}
                >
                  <RefreshCw />
                  刷新
                </button>
              )}
            </header>
            {data.priorDate && (
              <a
                className="mn-prior"
                href={'/slack?tc=' + data.dm + '&t=' + data.priorTs}
                target="_blank"
                rel="noreferrer"
              >
                对比 {date(data.priorDate)} 发出的上期月报 <ArrowUpRight />
              </a>
            )}
            <div className="mn-stats">
              {channels.map(({ key, label }) => (
                <div key={key}>
                  <span>{label}</span>
                  <b>
                    {values[key + 'Followers'] != null
                      ? count(Number(String(values[key + 'Followers']).replaceAll(',', ''))).replace(
                          'NaN',
                          '请核对',
                        )
                      : '待补充'}
                  </b>
                  {data.base[key] != null && <small>上期 {count(data.base[key])}</small>}
                </div>
              ))}
            </div>
            {!delivered && (
              <>
                <div
                  className="mn-import"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    void parse(Array.from(e.dataTransfer.files));
                  }}
                  onPaste={(e) => {
                    if (e.clipboardData.files.length) {
                      e.preventDefault();
                      void parse(Array.from(e.clipboardData.files));
                    }
                  }}
                >
                  <input
                    hidden
                    aria-label="选择数据截图"
                    type="file"
                    accept="image/png,image/jpeg,image/webp,.csv,.xlsx"
                    multiple
                    ref={upload}
                    onChange={(e) => {
                      void parse(Array.from(e.target.files ?? []));
                      e.target.value = '';
                    }}
                  />
                  <button disabled={disabled} onClick={() => upload.current?.click()}>
                    <FileUp />
                    {busy === 'read' ? '正在识别…' : '导入 CSV、XLSX 或平台截图'}
                  </button>
                  <textarea
                    aria-label="粘贴平台数据"
                    placeholder="也可粘贴截图、后台数字或本月改进"
                    value={raw}
                    maxLength={12000}
                    rows={2}
                    disabled={!!busy}
                    onChange={(e) => {
                      setRaw(e.target.value);
                      mark(!!e.target.value || modified || hasEdit);
                    }}
                  />
                  {raw.trim() && (
                    <button disabled={disabled} onClick={() => void parse()}>
                      识别粘贴内容
                    </button>
                  )}
                  <small>自动读取已授权的 Slack 报表。也可拖入文件名含“小红书”或“公众号”的导出表。只保留统计结果。</small>
                </div>
                {data.exportError && <small>部分 Slack 导出表暂时无法读取，后台将重试。</small>}
                {channels.map((c) => (
                  <fieldset key={c.key}>
                    <legend>{c.label}</legend>
                    {['AsOf', 'Through'].map(type => {
                      const src = data.export?.sources?.[c.key + type];
                      if (!src) return null;
                      const label = (type === 'AsOf' ? '粉丝统计' : '内容明细 ' + src.count + ' 篇') + ' · ' + date(src.date);
                      return src.url
                        ? <a key={type} href={src.url} target="_blank" rel="noreferrer" className="mn-source">{label}<ArrowUpRight /></a>
                        : <small key={type}>{label} · 导出表</small>;
                    })}
                    {c.key === 'x' && data.export && !data.export.sources && (
                      <a href={data.export.url} target="_blank" rel="noreferrer" className="mn-source">
                        已读取 {data.export.count} 篇 · {date(String(data.export.values.xThrough))} 导出表
                        <ArrowUpRight />
                      </a>
                    )}
                    <div className="mn-fields">
                      {field(c.key + 'Followers', c.label + '粉丝总数', '当前总粉丝')}
                      {field(c.key + 'New', '新增粉丝', '选填，非净增')}
                      {field(c.key + 'Title', c.title, '英文标题', true)}
                      {field(c.key + c.reach, c.unit + '量', '单篇数据')}
                      {field(c.key + 'Follows', '单篇涨粉', '选填')}
                    </div>
                    <details>
                      <summary>单篇互动数据</summary>
                      <div className="mn-fields">
                        {Object.entries({ ...extra, ...c.optional })
                          .filter(([k]) => k !== 'Follows')
                          .map(([k, label]) => field(c.key + k, label))}
                      </div>
                    </details>
                  </fieldset>
                ))}
                <details className="mn-notes">
                  <summary>渠道改进与下一步</summary>
                  {field('improvement', '本月改进', '已执行的动作，英文', true)}
                  {field('plan', '下一步建议', '下月计划，英文', true)}
                </details>
                {modified && error && (
                  <div role="alert" className="mn-alert">
                    {error}
                  </div>
                )}
                {modified && (
                  <div className="mn-save">
                    <button
                      className="mn-flat"
                      disabled={disabled}
                      onClick={() => {
                        setChanges({});
                        warn('');
                        mark(hasEdit || !!raw);
                      }}
                    >
                      撤销更改
                    </button>
                    <button className="mn-action" disabled={disabled || !!raw.trim()} onClick={() => void save()}>
                      {busy === 'save' ? '正在更新…' : '保存并更新英文稿'}
                    </button>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      </div>
    </>
  );
}
