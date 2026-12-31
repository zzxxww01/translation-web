import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { apiClient } from '@/shared/api/client';
import { displayTime, markFollowup, writeValidated, type Followup, type MonthlySummary } from './api';
import { type Row } from './deliveryRows';
import { Guide, Heading, Jump, Status, Steps } from './DeliveryControls';
import { ReplyDraft } from './ReplyDraft';
import { useDelivery } from './useDelivery';
import type { Report } from './Monthly';

function Message({ row, note, quoted }: { row: Row; note: Followup; quoted: boolean }) {
  const { board, record, run, busy, refresh, choose, rows } = useDelivery();
  const direct = note.kind === 'dm';
  const channel = note.kind === 'channel';
  const hasReply = (direct || channel || note.draft) && note.state !== 'done';
  const relatedPost = note.reviewId && rows.find(r => r.id === note.reviewId);
  const used = board.workspace?.usage[note.id]?.slack?.reply?.stamp === note.version;
  const channelLabel = direct ? '私信' : channel ? '频道' : note.kind === 'other' ? '站外' : '';
  const processing = note.production?.find(s => s.kind === 'reply');
  return <section className="dl-message">
    <div className="dl-links">
      <h3>{channelLabel} · {note.author}</h3>
      {used && <b>已复制</b>}
      <Jump url={note.url}>原讨论</Jump>
      {(direct || channel) && <Jump url={note.permalink}>在 Slack 打开</Jump>}
    </div>
    {note.note && !quoted && <p className="dl-quote">{note.note}</p>}
    {relatedPost && <button onClick={() => choose(relatedPost)}>查看关联配文 · {relatedPost.title}</button>}
    {processing && !note.draft ? <Guide>回复草稿 · {processing.message}</Guide>
      : hasReply && <ReplyDraft key={note.id + note.version + note.draft} item={note}
        quoted={quoted && note.note.length < 280}
        onCopied={() => record({ ...row, id: note.id, platform: 'slack' }, 'reply', note.version)} />}
    {note.state === 'done' && note.resolvedBy === 'manual' && <button disabled={busy} onClick={() => run(async () => {
      await markFollowup(note); refresh();
    })}>恢复跟进</button>}
  </section>;
}

export function MessagePane({ row, note }: { row: Row; note: Followup }) {
  const ack = note.acknowledgedAt;
  const timeline = [...(note.context || []), ...(row.related || note.context?.length ? [{
    mine: false, at: note.postedAt, author: note.author, text: note.note, url: note.url,
  }] : [])].sort((a, b) => a.at - b.at);
  return <>
    <div className="dl-scroll"><div className="dl-paper">
      <Heading row={row} label={row.related ? '私信与频道跟进' : row.tag} />
      <Guide warning={note.state === 'waiting'}>
        {row.related ? ack ? '这条私信指向下方的频道请求。你已在频道回应，发布进度仍需单独确认。'
          : '这条私信和频道请求指向同一件事，可以分别取用回复。'
          : note.state === 'done' ? '该跟进已处理，保留原讨论供对照。'
          : ack ? '你已在频道回应。需要继续跟进时，可用下面的草稿。'
          : note.state === 'waiting' ? '还缺对方提供的素材，可先复制催办草稿。'
          : note.kind === 'other' && note.draft ? '这段回复给站外咨询人使用，请核实对方后再粘贴。'
          : note.kind === 'asset' ? '这是同一素材的讨论记录。已完成的字幕成片和配文在关联任务中。'
          : '核对原话和回复草稿，可在下方直接改写。'}
      </Guide>
      {!!timeline.length && <ol className="dl-timeline">{timeline.map((event, i) => <li key={i}>
        <time>{displayTime(event.at)}</time><div>
          <Jump url={event.url}>{event.mine ? '你已回应' : event.author || '原请求'}</Jump>
          <p>{event.text}</p>
        </div>
      </li>)}</ol>}
      <Message row={row} note={note} quoted={!!timeline.length} />
      {row.related && <Message row={row} note={row.related} quoted={timeline.some(e => e.at === row.related?.postedAt)} />}
      <Status row={row} />
    </div></div>
    <Steps row={row} hint={note.kind === 'asset' ? '原讨论已保留' : '复制草稿后由你决定是否发送'} actions={[]} />
  </>;
}

const endpoint = '/review/monthly/report';
export function ReportPane({ row, report }: { row: Row; report: MonthlySummary }) {
  const { run, record } = useDelivery();
  const params = { period: report.period };
  const query = useQuery({
    queryKey: ['delivery-report', report.period, report.status, report.missing],
    queryFn: ({ signal }) => apiClient.get<Report>(endpoint, { signal, params, retry: false }),
    refetchInterval: 60000, retry: false,
  });
  const data = query.data;
  const missing = data?.missing ?? report.missing;
  const complete = data?.status === 'ready' && !missing.length;
  const due = data?.due === data?.today ? '今天到期' : data?.status === 'sent' ? '已交付' : '月报';
  const body = data?.body?.trim();
  const importUrl = '/workbench?report=monthly&focus=data&period=' + encodeURIComponent(report.period);
  function copy() {
    if (!data || !body) return;
    run(async () => {
      const validation = apiClient.get<Report>(endpoint, { params, retry: false }).then(fresh => {
        if (fresh.version !== data.version || fresh.dm !== data.dm || fresh.body !== data.body ||
          fresh.status !== data.status || fresh.period !== data.period) {
          void query.refetch();
          throw new Error('月报有新数据，请重新审核');
        }
      });
      await writeValidated(body, validation);
      toast.success(complete ? '已复制正式月报' : '已复制进展稿，未发送');
      await record(row, 'body', data.version);
    });
  }
  const month = Number(report.period.slice(5));
  const last = new Date(Number(report.period.slice(0, 4)), month, 0).getDate();
  return <>
    <div className="dl-scroll"><div className="dl-paper">
      <Heading row={row} label={due} />
      <Guide warning={!!missing.length}>
        {query.isError ? <button onClick={() => void query.refetch()}>数据暂不可用，点此重试</button>
          : !data ? '正在核对月末数据…' : missing.length ?
            <span><b>还缺 {missing.length} 项，只能复制进展稿。</b> 月末数据补齐后，正式月报会自动更新。</span>
            : complete ? '月末数据齐全，英文月报已备好。' : '查看月报记录'}
        <Jump url={importUrl}>导入或核对数据</Jump>
      </Guide>
      {data && <>
        {(['小红书', '公众号'] as const).map((platform, i) => {
          const key = i ? 'w' : 'x';
          const source = data.export?.sources?.[key + 'Through'];
          const fans = data.export?.sources?.[key + 'AsOf'];
          const needed = missing.filter(s => s.includes(platform)).map(s => s.replace(platform, ''));
          return <div className="dl-metric" key={platform}><h3>{platform}</h3><div>
            <b>{needed.length ? '缺' + needed.join('、') : '统计已齐'}</b>
            {source && <p>导出表截至 {source.date}，共 {source.count} 条。<Jump url={source.url}>来源</Jump></p>}
            {fans && <p>粉丝统计截至 {fans.date}。<Jump url={fans.url}>来源</Jump></p>}
            {!source && !fans && !!needed.length && <p>尚未找到覆盖月末的完整报表。</p>}
          </div></div>;
        })}
        {missing.length > 0 && <p className="dl-hint">统计期为 {month} 月 1 日至 {last} 日。可等待已授权的 Slack 报表，或导入 CSV、XLSX、后台截图。</p>}
        {data.exportError && <p className="dl-hint">部分报表暂时无法读取，后台将重试。</p>}
        {body && <><h3 className="dl-sub">{complete ? '正式英文月报' : data.status === 'sent' ? '已交月报' : '给 Michelle 的进展说明'}</h3>
          <div className="dl-quote">{body}</div></>}
        <div className="dl-links"><Jump url={data.dm ? '/slack?c=' + data.dm : undefined}>Michelle 私信</Jump>
          <Jump url={data.slackUrl}>在 Slack 打开</Jump>
          <Jump url={importUrl}>编辑月报与查看明细</Jump></div>
      </>}
    </div></div>
    <Steps row={{ ...row, steps: { body: data?.version } }}
      actions={body && data?.status !== 'sent' ? [{ key: 'body', text: complete ? '复制正式月报' : '复制进展稿', onClick: copy }] : []}
      hint={complete ? '审核后复制，交付由你确认' : '只使用可核实的当月数据'} />
  </>;
}
