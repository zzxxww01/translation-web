import { useState } from 'react';
import { ArrowUpRight, ClipboardCopy, Sparkles, Undo2 } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { apiClient } from '@/shared/api/client';
import { REQUEST_TIMEOUTS } from '@/shared/constants';
import type { ComposeResult, ProcessResult } from '@/shared/types';
import { boardKey, CopyFailure, loadBoard, writeValidated, type Followup } from './api';

type Draft = { text: string; before?: string };

export function ReplyDraft({ item, onCopied, quoted }: { item: Followup; onCopied?: () => Promise<void>; quoted?: boolean }) {
  // Ephemeral only. Returning to this task restores typing, but never across a source change.
  const client = useQueryClient();
  const key = ['followup-draft', item.id, item.version];
  const source = useQuery({
    queryKey: ['followup-source', item.id, item.version],
    queryFn: ({ signal }) => apiClient.get<{ text: string; images: string[] }>(
      '/review/followups/' + encodeURIComponent(item.id) + '/source',
      { signal, retry: false, params: { version: item.version } },
    ),
    enabled: item.state === 'open' && (item.kind === 'dm' || item.kind === 'channel'),
    staleTime: 30000,
    gcTime: 60000,
    retry: false,
  });
  const [draft, change] = useState(() => client.getQueryData<Draft>(key) ?? { text: item.draft });
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const text = draft.text.trim();
  const canPaste = status === '已复制，尚未发送' && item.permalink &&
    /^https:\/\/(?:[a-z0-9-]+\.)+slack\.com\/archives\/[CDG][A-Z0-9]+\/p\d+(?:\?thread_ts=[\d.]+&cid=[CDG][A-Z0-9]+)?$/i.test(item.permalink);
  const compose = !!text;
  const label = !compose ? '帮我拟回复' : /[\u3400-\u9fff]/u.test(text) ? '转成英文' : '润色英文';
  function set(next: Draft) {
    client.setQueryData(key, next);
    change(next);
    setStatus('');
  }
  async function suggest() {
    if (busy) return;
    setBusy(true);
    setStatus('');
    const config = { timeout: REQUEST_TIMEOUTS.SHORT_FORM_LLM, retry: false } as const;
    try {
      const variants = compose
        ? (await apiClient.post<ComposeResult>('/slack/compose', { content: text, conversation_history: [] }, config)).versions
        : (await apiClient.post<ProcessResult>('/slack/process', { message: item.note, conversation_history: [] }, config)).suggested_replies;
      const reply = variants.find(v => v.version === 'B' && v.english?.trim()) ?? variants.find(v => v.english?.trim());
      if (!reply) throw new Error();
      set({ text: reply.english.trim(), before: draft.text });
      setStatus('请核对内容后复制');
    } catch {
      setStatus('生成失败，已保留原文，可重试');
    } finally {
      setBusy(false);
    }
  }
  async function copy() {
    if (!text || busy) return;
    setBusy(true);
    try {
      const validate = loadBoard(new AbortController().signal).then(board => {
        if (!board.followups?.some(r => r.id === item.id && r.version === item.version && r.state === item.state &&
            r.draft === item.draft)) {
          void client.invalidateQueries({ queryKey: boardKey });
          throw new Error();
        }
      });
      await writeValidated(text, validate);
      setStatus('已复制，尚未发送');
      if (onCopied) {
        try { await onCopied(); } catch { setStatus('已复制，进度未能记录'); }
      }
    } catch (e) {
      setStatus(e instanceof CopyFailure ? '请选中文字手动复制' : '无法确认这是最新跟进，请刷新后再试');
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="wk-reply">
      {source.isError && <p>原消息暂时不可用，请查看 Slack。</p>}
      {source.data && (
        <div className="wk-evidence">
          {!quoted && source.data.text && source.data.text !== item.note && <p>{source.data.text}</p>}
          {source.data.images?.map((id, i) => {
            const url = '/api/slack-inbox/files/' + encodeURIComponent(id);
            return <a key={id} href={url} target="_blank" rel="noreferrer">
              <img src={url} loading="lazy" alt={'查看原图 ' + (i + 1)} />
            </a>;
          })}
        </div>
      )}
      <textarea
        aria-label="回复草稿" placeholder="写下想回复的内容，中文也可以" disabled={busy}
        rows={Math.max(3, Math.min(9, Math.ceil(draft.text.length / 80) + 1))}
        value={draft.text} onChange={e => set({ ...draft, text: e.target.value })}
        onKeyDown={e => {
          if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void copy();
          }
        }}
      />
      <div>
        <span role="status">{busy ? '处理中…' : status || '可直接改写 · 仅复制，由你发送'}</span>
        <div className="wk-tools">
          {draft.before !== undefined && (
            <button disabled={busy} onClick={() => set({ text: draft.before! })}><Undo2 />撤销改写</button>
          )}
          {item.kind !== 'other' && <button disabled={busy || (!compose && !item.note)} onClick={suggest}
            title={compose ? '用写作模型处理输入框中的文字' : '用写作模型根据上方摘要起草，结果需审核'}>
            <Sparkles />{label}
          </button>}
          <button className="wk-copy" title="Ctrl / ⌘ + Enter" disabled={busy || !text} onClick={copy}>
            <ClipboardCopy />复制回复
          </button>
          {canPaste && <a className="wk-paste" href={item.permalink} target="_blank" rel="noreferrer">
            去 Slack 粘贴<ArrowUpRight />
          </a>}
        </div>
      </div>
    </div>
  );
}
