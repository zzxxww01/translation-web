import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import { pasteArticle, renderEdition, type Edition, type Grant } from '@/features/wechat/pasteArticle';
import { writeRichClipboard } from '@/features/wechat/copy';
import { loadBoard, writeValidated, type Followup, type Output, type Supplement } from './api';
import { separateTitle, type Row } from './deliveryRows';
import { downloadMarkdown } from './deliveryFiles';
import { useDelivery } from './useDelivery';
import { Guide, Heading, Jump, Status, Steps } from './DeliveryControls';

export function SupplementPane({ row, supplement }: { row: Row; supplement: Supplement }) {
  return <>
    <div className="dl-scroll"><div className="dl-paper">
      <Heading row={row} label="已发长文" />
      <Guide>{row.action}，保留已发原稿。<Jump url={'/articles/' + encodeURIComponent(supplement.project)}>原项目</Jump></Guide>
      <Additions supplement={supplement} />
    </div></div>
    <Steps row={row} actions={[]} hint="不会覆盖已发版本" />
  </>;
}

function Additions({ supplement }: { supplement: Supplement }) {
  const { run, busy } = useDelivery();
  return <>
      {supplement.patches.map((patch, i) => <div className="dl-patch" key={i}>
        <p>{patch.source}</p><div className="dl-text">{patch.text}</div>
        <button className="dl-btn" disabled={busy} onClick={() => run(async () => {
          await writeValidated(patch.text, loadBoard(new AbortController().signal).then(b => {
            if (!b.workspace?.supplements?.some(s => s.project === supplement.project &&
              s.version === supplement.version && s.patches[i]?.text === patch.text)) throw new Error('补译有变化，请刷新列表');
          }));
          toast.success('已复制补译');
        })}>复制第 {i + 1} 处补译</button>
      </div>)}
      {supplement.galleries?.map(group => <div key={group.position} className="dl-patch">
        <h3>原文第 {group.position} 组图</h3><p>第一张为原有首图，后面是按原顺序补齐的图片。</p>
        <div className="dl-figures">{group.figures.map((name, i) => {
          const url = '/api/wechat/figures/' + encodeURIComponent(name);
          return <div key={name}>
            <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={'组图 ' + (i + 1)} loading="lazy" /></a>
            {i ? <a href={url} download={'图组' + group.position + '-' + (i + 1) + '.' + name.split('.').pop()}>取第 {i + 1} 张</a> : <span>已有首图</span>}
          </div>;
        })}</div>
      </div>)}
  </>;
}

function frame(body: string) {
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">' +
    '<style>body{margin:0 auto;max-width:690px;padding:6px 12px 48px;background:white;overflow-wrap:anywhere}' +
    'a{pointer-events:none}img{object-fit:contain}table{table-layout:fixed}</style></head><body>' +
    body.replaceAll('<img ', '<img loading="lazy" referrerpolicy="no-referrer" ') + '</body></html>';
}

export function ArticlePane({ row, note, output }: { row: Row; note: Followup; output: Output }) {
  const { run, busy, record, refresh } = useDelivery();
  const project = output.project && encodeURIComponent(output.project);
  const path = '/wechat/articles/' + project;
  const params = { key: note.id, output: output.key };
  const query = useQuery({
    queryKey: ['delivery-article', project, note.id, output.key, row.layout?.version],
    queryFn: ({ signal }) => apiClient.get<Edition>(path, {
      params: { ...params, full: true }, signal, retry: false,
    }).then(renderEdition),
    enabled: !!project && output.state === 'ready' && note.state !== 'done',
    retry: false, staleTime: 30000, gcTime: 60000, refetchOnWindowFocus: false,
    refetchInterval: q => ['pending', 'preparing', 'retry'].includes(q.state.data?.state ?? '') ? 6000 : false,
  });
  const edition = query.data;
  const split = useMemo(() => separateTitle(edition?.html || ''), [edition?.html]);
  const outdated = !!row.layout?.version && !!edition && row.layout.version !== edition.version;
  const ready = !outdated && !query.isError && edition?.state === 'ready' && !!edition.version && !!edition.html;
  const title = (row.layout?.original === split.title && row.layout?.heading) || split.title || row.title;
  const view = useMemo(() => frame(split.body), [split.body]);
  const archived = note.id.startsWith('archive-') || output.project?.startsWith('archive-');
  const restored = note.archiveKind === 'restored' && note.sentProject;
  const editor = archived ? undefined : project && '/articles/' + project;
  function reload() { void query.refetch(); refresh(); }

  function copyTitle() {
    if (!ready) return;
    run(async () => {
      const validate = apiClient.get<Edition>(path, { params, retry: false }).then(current => {
        if (current.version !== edition.version || current.state !== 'ready') {
          reload();
          throw new ApiErrorWrapper('文章已更新，请审核最新排版', 409);
        }
      });
      await writeValidated(title, validate);
      toast.success('已复制公众号标题');
      await record(row, 'title');
    });
  }
  function copyBody(whole: boolean) {
    if (!ready) return;
    const { version, html, total } = edition;
    run(async () => {
      const content = apiClient.post<Grant>(path + '/copy', { version }, { params, retry: false })
        .then(grant => pasteArticle(whole ? html! : split.body, grant, version!, total));
      try {
        await writeRichClipboard(content);
      } catch {
        try { await content; } catch {
          reload();
          throw new Error('正文版本或图片有变动，请重新审核');
        }
        throw new Error('浏览器未允许复制图文，请允许访问剪贴板后重试');
      }
      toast.success(whole ? '已复制含原题的全文' : '已复制带图正文，请粘贴后等待图片转存');
      await record(row, 'body');
    });
  }
  return <>
    <div className={'dl-scroll' + (ready ? ' dl-article' : '')}>
      <div className="dl-paper">
        <Heading row={row} label={restored ? '已发稿修复副本 · ' + row.tag
          : note.archiveKind === 'library' ? '往期 · ' + row.tag
          : archived ? '历史长文 · ' + row.tag : row.history ? '公众号 · 历史未确认' : '公众号图文'} title={title} />
        {ready ? <>
          <Guide>
            <span><b>{edition.total ? edition.total + ' 张图已处理' : '排版已完成'}</b> · {restored
              ? '修复内容已合入本页，原稿与发布记录保持不变。' : '标题单独复制，正文保留配图、小标题和链接。'}</span>
            {restored ? <Jump url={'/articles/' + encodeURIComponent(restored)}>查看原项目</Jump> : <Jump url={editor}>对照编辑</Jump>}
          </Guide>
          <div className="dl-links">
            <span>{output.label}</span>
            <button disabled={busy || !ready} onClick={() => run(() => downloadMarkdown(note, output, split.title, title))}>下载 Markdown</button>
            {split.title && title !== split.title && <details><summary>已准备短标题 · 查看原题</summary>{split.title}</details>}
            <button disabled={busy} onClick={() => copyBody(true)}>另复制含原题全文</button>
            <Jump url="https://mp.weixin.qq.com/">公众号后台</Jump>
          </div>
          {row.addendum && <details className="dl-additions">
            <summary>查看单独的补译或补图</summary>
            <div><Additions supplement={row.addendum} /></div>
          </details>}
        </> : <Guide warning={!!query.error || outdated || edition?.state === 'blocked'}>
          {note.state === 'done' ? '已处理，可在文章项目中查看原稿。'
            : query.isError || outdated ? '译稿或图片已更新。' : edition?.state === 'blocked' ? '正在复查缺译段落。'
            : output.state !== 'ready' ? output.message : edition?.state === 'retry' ? '后台正在补齐配图。' : '正在读取最新公众号排版…'}
          {(query.isError || outdated) && <button onClick={reload}>重新读取</button>}
          <Jump url={editor}>打开文章项目</Jump>
        </Guide>}
      </div>
      {ready && <iframe key={edition.version} title="公众号排版正文" sandbox="allow-same-origin" srcDoc={view} />}
      <Status row={row} />
    </div>
    <Steps row={row} actions={ready ? [
      { key: 'title', text: '复制标题', onClick: copyTitle },
      { key: 'body', text: '复制带图正文', onClick: () => copyBody(false) },
    ] : []} hint={ready ? '粘贴后请等待图片转存完成' : '排版就绪后可取用'} />
  </>;
}
