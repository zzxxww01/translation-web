import { useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { toast } from 'sonner';
import { type Followup, type Output, writeValidated } from './api';
import { useDelivery } from './useDelivery';
import type { Row } from './deliveryRows';
import { Guide, Heading, Jump, Status, Steps } from './DeliveryControls';
import { cutFile, outputUrl, readResult, takeCut } from './deliveryFiles';

export function Cut({ note, output, row }: { note: Followup; output: Output; row: Row }) {
  const file = cutFile(output);
  const { run, busy } = useDelivery();
  const text = useQuery({
    queryKey: ['delivery-cut', note.id, output.key, output.job],
    queryFn: ({ signal }) => readResult(note, output, signal),
    enabled: !!file, retry: false, staleTime: 60000,
  });
  const transcript = output.kind === 'transcript';
  function copy() {
    const data = text.data;
    if (data) run(async () => {
      await writeValidated(data.text, readResult(note, output).then(fresh => {
        if (fresh.version !== data.version || fresh.text !== data.text) throw new Error('字幕已更新，请重新审核');
      }));
      toast.success('已复制' + (transcript ? '双语稿' : '中文字幕'));
    });
  }
  const projectUrl = output.project && '/media?p=' + encodeURIComponent(output.project) +
    (output.job ? '&job=' + encodeURIComponent(output.job) : '');
  if (!file || text.isError) return <Guide warning>
    <span>{text.isError ? '字幕或素材有变动。' : output.message || '正在制作字幕。'}</span>
    {text.isError && <button onClick={() => void text.refetch()}>重新读取</button>}
    <Jump url={projectUrl}>查看进度</Jump>
  </Guide>;
  return <>
    <div className="dl-cut">
      {!transcript && <video key={output.job} src={outputUrl(output, file) + '#t=0.1'} controls playsInline preload="metadata" aria-label="字幕成片" />}
      <div>
        <h3>{transcript ? '中英双语稿' : '已加字幕的成片'}</h3>
        {text.data && <p>{text.data.text.split('\n').filter(Boolean).length} 行{transcript ? '文字' : '中文字幕'} · {file}</p>}
        <div className="dl-links">
          {output.files?.filter(name => name !== file).map(name => <button key={name} disabled={busy}
            onClick={() => run(() => takeCut(note, output, name, row.title))}>
            <Download />{name === '中文.srt' ? '中文字幕 SRT' : name === '成品.zip' ? '成品 ZIP' : name}
          </button>)}
          <Jump url={projectUrl}>{transcript ? '音频项目' : '编辑字幕'}</Jump>
        </div>
      </div>
    </div>
    {text.data && <details className="dl-more" open={transcript || undefined}>
      <summary>{transcript ? '查看双语稿' : '逐行审核字幕'}</summary>
      <p>{text.data.text}</p><button onClick={copy} disabled={busy}>复制{transcript ? '双语稿' : '字幕'}</button>
    </details>}
  </>;
}

export function MediaPane({ row, note, output }: { row: Row; note: Followup; output: Output }) {
  const { run, record } = useDelivery();
  const file = cutFile(output);
  return <>
    <div className="dl-scroll"><div className="dl-paper">
      <Heading row={row} />
      <Cut note={note} output={output} row={row} />
      <Status row={row} />
    </div></div>
    <Steps row={row} actions={file ? [{ key: 'media', download: true,
      text: output.kind === 'transcript' ? '取双语稿' : '取字幕成片',
      onClick: () => run(async () => { await takeCut(note, output, file, row.title); await record(row, 'media'); }),
    }] : []} hint={file ? '核对成品后下载' : '准备好后自动更新'} />
  </>;
}
