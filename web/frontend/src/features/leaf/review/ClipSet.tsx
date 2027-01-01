import { useState, type ReactNode } from 'react';
import { Copy, Download, Play, X } from 'lucide-react';
import { toast } from 'sonner';
import type { ReviewItem } from './api';
import { captionParts, clipUrl, copyCaption, takeVideo } from './deliveryFiles';
import { useDelivery } from './useDelivery';

function Clip({ item, fid, single }: { item: ReviewItem; fid: string; single: boolean }) {
  const { run, busy } = useDelivery();
  const [open, show] = useState(false);
  const [error, fail] = useState(false);
  const cut = item.delivery?.pack?.cuts?.[fid];
  if (!cut) return null;
  const orientation = cut.width === cut.height ? '方版' : cut.width > cut.height ? '横版' : '竖版';
  const seconds = Math.round(cut.seconds);
  const length = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
  const label = orientation + ' · ' + (cut.dual ? '中英字幕' : '中文字幕') + ' · ' + length;
  return <div className="dl-clip">
    <div>
      <button aria-expanded={open} onClick={() => { show(!open); fail(false); }}>
        {open ? <X /> : <Play />}{open ? '收起' : '预览'}{label}
      </button>
      {!single && <button className="dl-btn" disabled={busy} onClick={() => run(() => takeVideo(item, fid))}>
        <Download />取{orientation}成片</button>}
    </div>
    {open && (error ? <p role="alert">成片暂时无法播放，请刷新核对当前版本。</p> :
      <video aria-label={label} src={clipUrl(item, fid)} playsInline controls preload="metadata"
        onError={() => fail(true)} />)}
  </div>;
}

export function ClipSet({ item, parts, pictures }: {
  item: ReviewItem; parts: ReturnType<typeof captionParts>; pictures: (positions: string[]) => ReactNode;
}) {
  const { run, busy } = useDelivery();
  const pack = item.delivery?.pack;
  if (!pack?.sets) return null;
  function materials(files: string[]) {
    return pack?.kind === 'pictures' ? pictures(files) :
      files.map(fid => <Clip key={fid} item={item} fid={fid} single={pack?.count === 1} />);
  }
  if (!parts.length) return <>{materials(pack.sets.flat())}</>;
  function copy(index: number, field: 'title' | 'body') {
    run(async () => {
      await copyCaption(item, index, field);
      toast.success('已复制第 ' + (index + 1) + ' 条' + (field === 'title' ? '标题' : '配文'),
        { id: 'copy-caption', duration: 1500 });
    });
  }
  return <div className="dl-clips">{parts.map((part, i) =>
    <section key={part.files[0]} aria-label={'第 ' + (i + 1) + ' 条配文'}>
      <header>
        <h3><b>{i + 1}</b>{part.title}</h3>
        <div className="dl-actions">
          <button className="dl-btn" disabled={busy} onClick={() => copy(i, 'title')}><Copy />复制本条标题</button>
          <button className="dl-btn" data-style="primary" disabled={busy} onClick={() => copy(i, 'body')}><Copy />复制本条配文</button>
        </div>
      </header>
      {materials(part.files)}
      <div className="dl-text">{part.body.split(/\r?\n\r?\n/).map((p, n) => <p key={n}>{p}</p>)}</div>
    </section>)}</div>;
}
