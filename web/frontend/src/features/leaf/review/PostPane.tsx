import { useEffect, useRef, useState } from 'react';
import { useBeforeUnload, useBlocker } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, ChevronLeft, ChevronRight, Download, PencilLine, X } from 'lucide-react';
import { toast } from 'sonner';
import { DeskLink } from '@/components/layout/DeskLinks';
import { canCopyDraft, confirmCopy, detailKey, displayTime, loadItem, updateItem, type Draft,
  type Platform, type ReviewItem, type ReviewSummary } from './api';
import { groupOf, promptFor, taskType } from './taskGroups';
import { platforms, type Row } from './deliveryRows';
import { captionParts, copyPicture, cutFile, fileUrl, pictureUrl, takeCut, takeImages, takePack, takePicture,
  takeVideo } from './deliveryFiles';
import { ClipSet } from './ClipSet';
import { type ButtonStep, Guide, Heading, Jump, Status, Steps } from './DeliveryControls';
import { useDelivery } from './useDelivery';
import { Cut } from './MediaPane';
import { postTiming } from './postTiming';

type Picture = { id: string; name?: string; at?: number };
function Gallery({ images, version, receipts, item, packed = false }: {
  images: Picture[]; version?: string; receipts?: boolean; item?: ReviewItem; packed?: boolean;
}) {
  const { run, busy } = useDelivery();
  const [index, select] = useState(0);
  const [failed, fail] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [open, setOpen] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const current = images[index] || images[0];
  const url = (image: Picture) => packed && item ? pictureUrl(item, image.id) : fileUrl(image.id, version);
  if (!images.length) return null;
  function shift(by: number) {
    setFeedback('');
    select(old => (old + by + images.length) % images.length);
  }
  return <>
    <div className="dl-gallery">
      {images.map((image, i) => <button key={image.id} title={image.name} onClick={() => {
        select(i);
        setFeedback('');
        setOpen(true);
        dialog.current?.showModal();
      }}>
        <img src={url(image)} alt={(receipts ? '回图 ' : '配图 ') + (i + 1)} loading="lazy"
          onError={() => fail(true)} />
        <span>{image.at ? displayTime(image.at) : i + 1}</span>
      </button>)}
    </div>
    {failed && <p className="dl-hint" role="alert">有图片未能加载，请刷新核对素材。</p>}
    <dialog className="dl-zoom" ref={dialog} aria-label={receipts ? '回传截图' : '配图大图'}
      onClose={() => setOpen(false)} onKeyDown={e => {
      if (e.key === 'ArrowRight') shift(1);
      if (e.key === 'ArrowLeft') shift(-1);
    }} onClick={e => { if (e.target === dialog.current) dialog.current?.close(); }}>
      <div><button disabled={images.length === 1} onClick={() => shift(-1)} aria-label="上一张"><ChevronLeft /></button>
        <span>{index + 1} / {images.length}</span>
        <button disabled={images.length === 1} onClick={() => shift(1)} aria-label="下一张"><ChevronRight /></button>
        {item && typeof navigator.clipboard?.write === 'function' && typeof ClipboardItem !== 'undefined' &&
          <button disabled={busy} className="dl-duplicate" onClick={() => run(async () => {
            try {
              await copyPicture(item, current.id, packed);
              setFeedback('已复制图片');
            } catch (error) {
              setFeedback(error instanceof Error ? error.message : '请点击「取原图」');
              throw error;
            }
          })}>复制图片</button>}
        {packed && item ? <button disabled={busy} className="dl-original" onClick={() => run(() => takePicture(item, current.id))}>
          <Download />取原图</button> :
          <a href={url(current)} download={current.name || current.id}><Download />取原图</a>}
        <button onClick={() => dialog.current?.close()} aria-label="关闭图片"><X /></button>
      </div>
      {feedback && <p className="dl-hint" role="status">{feedback}</p>}
      {open && <img key={current.id} alt={current.name || '放大查看'} src={url(current)} />}
    </dialog>
  </>;
}

type Edit = { original: ReviewItem; draft: Draft };
function Related({ row }: { row: Row }) {
  const { rows, choose } = useDelivery();
  const request = row.post?.requestUrl;
  if (!request) return null;
  const siblings = rows.filter(r => r.id !== row.id && r.post?.requestUrl === request);
  return <div className="dl-related">
    <Jump url={request}>查看点名要求</Jump>
    {siblings.length > 0 && <span>同一请求另有 {siblings.length} 篇</span>}
    {siblings.map(s => <button key={s.id} onClick={() => choose(s)}>
      {s.title} · {s.usage.published ? '已确认发布' : s.meta?.screens.length ? '已有回图' : s.history ? '历史未确认' : s.action}
      <ArrowUpRight />
    </button>)}
  </div>;
}

export function PostPane({ row, post }: { row: Row; post: ReviewSummary }) {
  const { show, busy, run, update, refresh, record, destination } = useDelivery();
  const [edit, set] = useState<Edit | null>(null);
  const dirty = !!edit && (edit.draft.title !== edit.original.title || edit.draft.body !== edit.original.body);
  const discard = () => !dirty || window.confirm('放弃尚未保存的手改内容？');
  useBeforeUnload(e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  const blocker = useBlocker(() => !discard());
  useEffect(() => { if (blocker.state === 'blocked') blocker.reset(); }, [blocker]);
  const detail = useQuery({
    queryKey: detailKey(post.id, post.version), queryFn: ({ signal }) => loadItem(post.id, signal),
    enabled: !edit, retry: false, staleTime: 10000, gcTime: 60000,
  });
  const item = edit?.original || detail.data;
  if (!item || detail.isError && !edit) return <div className="dl-empty" role="status">
    {detail.isError ? <><p>原稿暂时无法读取</p><button onClick={refresh}>重新加载</button></> : '正在读取最新稿件…'}
  </div>;
  const meta = item.delivery ?? row.meta;
  const screens = row.meta?.screens ?? meta?.screens ?? [];
  const files = item.materials?.files ?? [];
  const images = files.filter(f => f.kind === 'image');
  const original = files.find(f => f.kind !== 'image');
  const { related, output } = row;
  const file = cutFile(output);
  const internal = taskType(item) === '内部提醒';
  const media = row.kind === 'media';
  const ready = canCopyDraft(item);
  const mismatch = item.version !== post.version;
  const timing = !mismatch && !internal && postTiming(item.thread, item.source);
  const held = edit || !ready || mismatch || internal;
  const pack = item.delivery?.pack;
  const parts = captionParts(item.body, pack?.sets);
  const clip = pack?.readyClips === 1 ? pack.sets?.[0]?.[0] : undefined;
  const actions: ButtonStep[] = [];
  if (!held) {
    if (clip) actions.push({
      key: 'media', text: '取字幕成片', download: true,
      onClick: () => run(async () => { await takeVideo(item, clip); await record(row, 'media'); }),
    });
    else if (pack) actions.push({
      key: 'media', text: pack.kind === 'pictures' ? '取全部 ' + pack.count + ' 张图' : '取 ' + pack.count + ' 份字幕',
      download: true,
      onClick: () => run(async () => { await takePack(item); await record(row, 'media'); }),
    });
    else if (media && file && output && related) actions.push({
      key: 'media', text: output.kind === 'transcript' ? '取双语稿' : '取字幕成片', download: true,
      onClick: () => run(async () => {
        await takeCut(related, output, file, item.title);
        await record(row, 'media');
      }),
    });
    else if (images.length) actions.push({
      key: 'media', text: '取 ' + images.length + ' 张图', download: true,
      onClick: () => run(async () => { await takeImages(item); await record(row, 'media'); }),
    });
    if (!parts.length) {
      if (item.title) actions.push({ key: 'title', text: '复制标题', onClick: () => take('title') });
      actions.push({ key: 'body', text: media ? '复制配文' : '复制正文', onClick: () => take('body') });
    }
  }
  const compare = '/workbench?review=' + encodeURIComponent(item.id) + '&mode=compare';
  const changed = !!meta?.note;
  const note = meta?.note || (meta?.origin === '帖子页保存稿' ? '已与帖子页保存稿对齐，保留选定的标题和正文。'
    : meta?.origin === '回图核对稿' ? '已按你的回图核对文案。'
    : item.manual ? '保留了你改过的版本。' : '已翻译并润色。');
  const status = pack?.kind === 'pictures' ? (parts.length
    ? parts.length + ' 条配文已配好 ' + pack.count + ' 张原图。点图可单独下载。'
    : '图片包包含 ' + pack.count + ' 张原图。')
    : media && file ? '默认取带字幕的成片，原片仅供对照。'
    : images.length ? '已按原帖顺序整理 ' + images.length + ' 张图。' : '';
  function take(key: 'title' | 'body') {
    if (!item) return;
    run(async () => {
      const latest = await confirmCopy(item, key);
      if (latest !== item) await update(latest);
      toast.success(key === 'title' ? '标题已复制' : '正文已复制，未发布');
      await record(row, key);
    });
  }
  function save() {
    if (!edit || mismatch) return;
    const draft = { title: edit.draft.title.trim(), body: edit.draft.body.trim() };
    if (!draft.title || !draft.body) { toast.error('请保留标题和正文'); return; }
    run(async () => {
      const updated = await updateItem(edit.original, 'edit', draft);
      await update(updated);
      set(null);
      toast.success('已保存手改稿');
    });
  }
  return <>
    <div className="dl-scroll"><div className="dl-paper">
      <Heading row={row} title={item.title} label={internal ? '内部提醒' : item.taskType || row.tag}>
        {!internal && <select aria-label="取用平台" value={row.platform} disabled={busy || !!edit}
          onChange={e => destination(row, e.target.value as Platform)}>
          {(['xhs', 'wechat', 'other'] as const).map(k => <option key={k} value={k}>{platforms[k]}</option>)}
        </select>}
        {!edit && ready && !internal && (item.state !== 'done' || item.completeOnly) &&
          <button className="dl-edit" disabled={busy} onClick={() => {
          set({ original: item, draft: { title: item.title, body: item.body } });
        }}><PencilLine />微调</button>}
      </Heading>
      {mismatch ? <Guide warning>最新原稿有变动。{edit ? '你的修改仍保留在下方，先另存修改再对照。' :
        <button onClick={refresh}>读取最新版本</button>}</Guide> :
        <Guide warning={!ready || !!item.blocked}>
          <span>{internal || !ready ? promptFor(post) : <>
            <b>{note}</b> {status}{!!screens.length && ' 已有回图，发布状态由你确认。'}
          </>}</span>
          {item.state === 'ignored' ? <button onClick={() => run(async () => update(await updateItem(item, 'retry')))}>恢复原稿</button>
            : !ready && groupOf(item) !== 'paused' ? <DeskLink to={compare}>核对版本</DeskLink>
            : <button onClick={() => show({ type: 'source', item })}>看原稿</button>}
        </Guide>}
      {timing && <details className="dl-more dl-timing" key={item.version}>
        <summary>Slack 排期 · {timing.label}<span>查看原话</span></summary>
        {timing.evidence.map((m, i) => <p key={i}>
          <b>{m.who}</b> · {displayTime(m.time)}<br />{m.text}
        </p>)}
      </details>}
      {row.changed.length > 0 && <p className="dl-hint">原稿已更新，底部只提示需要重新取用的部分。</p>}
      <Related row={row} />
      {media && !pack && (related && output ? <Cut note={related} output={output} row={row} /> :
        !item.historyOnly && <Guide warning>字幕成片尚未就绪，配文可单独取用。<Jump url={item.assetUrl}>核对视频来源</Jump></Guide>)}
      {!!images.length && (held || pack?.kind !== 'pictures' || !pack.sets) &&
        <Gallery key={item.version} images={images} version={item.version} item={held ? undefined : item} />}
      {item.materials?.quote && <div className="dl-links"><Jump url={item.materials.quote}>查看引用原帖</Jump></div>}
      {edit ? <div className="dl-editing" onKeyDown={e => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); save(); }
      }}>
        <label>标题<input value={edit.draft.title} disabled={busy} onChange={e => set({ ...edit, draft: { ...edit.draft, title: e.target.value } })} /></label>
        <label>正文<textarea value={edit.draft.body} disabled={busy} rows={14}
          onChange={e => set({ ...edit, draft: { ...edit.draft, body: e.target.value } })} /></label>
      </div> : <>
        {!held && pack?.sets && <>
          <ClipSet key={item.version + pack.sha} item={item} parts={parts}
            pictures={positions => <Gallery item={item} packed
              images={positions.map(id => ({ id, name: item.title + '-配图' + id }))} />} />
          {clip && <div className="dl-links">
            <button disabled={busy} onClick={() => run(() => takePack(item))}>
              <Download />{images.length ? '取配图和字幕文件' : '取可编辑字幕'}</button>
          </div>}
        </>}
        {(!parts.length || held) && <>
          {media && <h3 className="dl-sub">随片配文</h3>}
          {item.body && <div className="dl-text">{item.body}</div>}
        </>}
      </>}
      {!!meta?.extraLinks?.length && <div className="dl-links">手改正文未收录
        {meta.extraLinks.map((link, i) => <Jump key={i} url={link}>{link}</Jump>)}</div>}
      {!!screens.length && <details className="dl-more">
        <summary>你回传的截图 · {displayTime(screens.at(-1)!.at)}</summary><Gallery receipts images={screens} />
      </details>}
      {item.previousEdition && <details className="dl-more"><summary>查看上一版{changed && ' · 自动修正前'}</summary>
        <b>{item.previousEdition.title}</b><p>{item.previousEdition.body}</p></details>}
      {item.source && <details className="dl-more"><summary>对照 Slack 原文</summary><p>{item.source}</p></details>}
      {original && !pack && <details className="dl-more"><summary>原片对照（未添加工作台字幕）</summary>
        {original.kind === 'video' ? <video src={fileUrl(original.id)} controls playsInline preload="none" />
          : <audio src={fileUrl(original.id)} controls preload="none" />}</details>}
      <div className="dl-links">
        {pack && <Jump url={item.slack_url}>查看 Slack 原始素材</Jump>}
        {!internal && <DeskLink to={compare}>校对记录与 AI 改稿<ArrowUpRight /></DeskLink>}
        {item.draft_id && <Jump url={'/post?draft=' + encodeURIComponent(item.draft_id)}>帖子页保存稿</Jump>}
        {item.platform && <span>原要求 · {item.platform}</span>}
        {!!item.body && <span>{item.chars} 字</span>}
      </div>
      {!edit && <Status row={row} />}
    </div></div>
    {edit ? <footer className="dl-steps"><span>保存后保留上一版</span><div className="dl-actions">
      <button disabled={busy} className="dl-btn" onClick={() => { if (discard()) set(null); }}>取消</button>
      <button className="dl-btn" data-style="primary" disabled={busy || mismatch} onClick={save}>保存手改</button>
    </div></footer> :
      <Steps row={row} actions={actions} hint={internal ? '内部跟进，无需发布' : held ? row.action :
        parts.length ? (pack?.kind === 'pictures' ? '逐条复制配文，配图可一次下载' : '逐条复制配文，字幕可一次下载') :
        media && !file && !pack && !item.historyOnly ? '配文可先取用，成片仍待补齐' : '按顺序取用，复制后留在本篇'} />}
  </>;
}
