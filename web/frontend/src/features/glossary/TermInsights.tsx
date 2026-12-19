import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { apiClient } from '@/shared/api/client';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/input';
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet';

type Item = {
  original: string; count: number; global_name: string;
  translations: Record<string, number>; examples: [string, string, string | null][];
};
type Action = 'add' | 'alias' | 'ignore' | 'undo';
type Scan = {
  version: number; synced: boolean; items: Item[]; skipped: number;
  history: { original: string; action: Action; value: string; time: string }[];
};
const labels = { add: '采纳', alias: '合并别名', ignore: '忽略', undo: '撤销' };

export function TermInsights({ refresh }: { refresh: () => Promise<unknown> }) {
  const [open, show] = useState(false);
  const [search, filter] = useState('');
  const [limit, more] = useState(25);
  const [draft, change] = useState<Record<string, string>>({});
  const [busy, lock] = useState(false);
  const [view, select] = useState('new');
  const { data, refetch, isFetching, isError } = useQuery({
    queryKey: ['glossary', 'insights'], enabled: open, retry: false,
    queryFn: ({ signal }) => apiClient.get<Scan>('/glossary/insights', { signal }),
  });
  const items = (data?.items ?? []).filter(t =>
    (view === 'new' ? !t.global_name : !!t.global_name) &&
    (t.original + ' ' + Object.keys(t.translations).join(' ')).toLowerCase().includes(search.trim().toLowerCase()));
  async function act(original: string, action: Action | 'sync', value = '') {
    if (!data || busy) return;
    lock(true);
    try {
      const result = await apiClient.post<{ synced: boolean }>(
        '/glossary/' + (action === 'sync' ? 'sync' : 'decisions'),
        { version: data.version, original, action, value }, { retry: false });
      if (result.synced) toast.success('已同步到共用词库');
      else toast.warning('请重试同步，当前仍可查看上次生成的词表');
      await refresh();
    } catch (e) { toast.error(e instanceof Error ? e.message : '操作失败，请刷新'); }
    finally { await refetch(); lock(false); }
  }
  return <Sheet open={open} onOpenChange={show}>
    <Button size="sm" variant="outline" onClick={() => show(true)}>候选词与同步</Button>
    <SheetContent aria-describedby={undefined} className="w-full overflow-y-auto sm:max-w-2xl">
      <SheetTitle>跨稿候选词</SheetTitle>
      <div className="my-3 flex flex-wrap items-center gap-2 text-sm">
        {isFetching ? '正在扫描文章和帖子…' : isError ? '读取失败' : data &&
          <span>全局 v{data.version} · {data.synced ? 'Agent 词表已同步' : '待同步'} · 跳过 {data.skipped} 份</span>}
        <Button size="sm" variant="outline" disabled={busy || isFetching} onClick={() => void refetch()}>重新扫描</Button>
        {data && !data.synced && <Button size="sm" disabled={busy} onClick={() => void act('', 'sync')}>重试同步</Button>}
      </div>
      <div className="my-4 flex flex-wrap gap-2">
        {([['new', '新词'], ['conflict', '译法差异'], ['history', '处理记录']] as const).map(([k, label]) =>
          <Button size="sm" key={k} variant={view === k ? 'default' : 'outline'}
            onClick={() => { select(k); filter(''); more(25); }}>{label}</Button>)}
      </div>
      {view === 'history' ? <>
        {!data?.history.length && '暂无记录'}
        {data?.history.map(h => <div className="my-3 flex flex-wrap items-center gap-2 text-sm" key={h.original}>
          <strong>{h.original}</strong>{labels[h.action]} {h.value} · {h.time.replace('T', ' ')}
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void act(h.original, 'undo')}>撤销</Button>
        </div>)}
      </> : <>
        <Input placeholder="搜索候选词或译法" value={search} onChange={e => { filter(e.target.value); more(25); }} />
        <p className="my-3 text-sm text-text-muted">{items.length} 个候选 · 同一篇只计一次，至少两份稿件出现。{view === 'conflict' && '已有全局规则，可回到全局词库修改。'}</p>
        {items.slice(0, limit).map(t => {
          const word = t.original;
          const value = draft[word] ?? Object.keys(t.translations)[0] ?? word;
          return <section key={word} className="mb-3 rounded-xl border border-border p-4 text-sm">
            <div className="flex justify-between gap-4"><strong>{word}</strong>{t.count} 份稿件</div>
            {t.global_name && <p>全局词条 {t.global_name}</p>}
            <p>{Object.entries(t.translations).map(([v,n]) => v + ' × ' + n).join(' / ')}</p>
            <details className="my-3 text-text-muted">
              <summary className="cursor-pointer">查看出处与原句</summary>
              {t.examples.map(([title, text], i) => <div className="my-2 break-words" key={i}><strong>{title}</strong><p>{text}</p></div>)}
            </details>
            {!t.global_name && <Input aria-label={word + ' 的译法或已有英文词条'} value={value} maxLength={160}
              onChange={e => change({ ...draft, [word]: e.target.value })} />}
            {!t.global_name && <p className="mt-1 text-xs text-text-muted">填中文后采纳，保留原词则保持英文。合并时填已有英文词条。</p>}
            <div className="mt-3 flex flex-wrap gap-2">
              {!t.global_name && <>
                <Button size="sm" disabled={busy || !value.trim()} onClick={() => void act(word,'add',value)}>采纳</Button>
                <Button size="sm" variant="outline" disabled={busy || !value.trim() || value === word} onClick={() => void act(word,'alias',value)}>合并别名</Button>
              </>}
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void act(word,'ignore')}>忽略</Button>
            </div>
          </section>;
        })}
        {items.length > limit && <Button variant="outline" onClick={() => more(limit + 25)}>再显示 25 条</Button>}
      </>}
    </SheetContent>
  </Sheet>;
}
