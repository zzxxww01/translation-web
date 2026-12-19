import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { apiClient } from '@/shared/api/client';
import { Button } from '@/components/ui/Button';
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet';

type Line = { key: string; source: string; text: string; label?: string; manual?: boolean; markdown?: (text: string) => string };
type Issue = { key: string; issues: string[]; after: string };
type Report = { version: number; matched: number; rows: Issue[] };
type Change = { key: string; before: string; after: string };
type Props = {
  rows: Line[]; project?: string; short?: boolean; sent?: boolean;
  locate?: (key: string) => void;
  apply: (changes: Change[]) => Promise<void> | void;
};

export function TermCheck({ rows, project, short, sent, apply, locate }: Props) {
  const [open, show] = useState(false);
  const [report, update] = useState<{ body: string; audit: Report }>();
  const [error, fail] = useState(false);
  const [refresh, reload] = useState(0);
  const [skip, ignore] = useState<string[]>([]);
  const [undo, remember] = useState<Change[]>([]);
  const [busy, lock] = useState(false);
  const body = rows.some(r => r.text.trim()) ? JSON.stringify({ project, short, rows: rows.filter(r => r.text.trim()).map(({ key, source, text }) => ({ key, source, text })) }) : '';
  useEffect(() => {
    if (!body) return;
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const audit = await apiClient.post<Report>('/glossary/check', JSON.parse(body), { signal: ctrl.signal, retry: false });
        if (!ctrl.signal.aborted) { update({ body, audit }); fail(false); }
      } catch { if (!ctrl.signal.aborted) fail(true); }
    }, 600);
    return () => { ctrl.abort(); clearTimeout(timer); };
  }, [body, refresh]);
  if (!body) return null;
  const byKey = new Map(rows.map(r => [r.key, r]));
  const audit = report?.body === body ? report.audit : undefined;
  const flagged = (audit?.rows ?? []).flatMap(item => {
    const row = byKey.get(item.key);
    if (!row) return [];
    const id = JSON.stringify([item.key, row.text, item.issues]);
    return skip.includes(id) ? [] : [{ ...item, row, id }];
  });
  const fixes = flagged.filter(r => !r.row.manual && r.row.text !== r.after)
    .map(r => ({ key: r.key, before: r.row.text, after: r.after }));
  async function run(changes: Change[], reverting = false) {
    if (!changes.length || busy || sent) return;
    if (changes.some(c => byKey.get(c.key)?.text !== c.before)) {
      toast.error('文稿已有新改动，已保留当前内容'); return;
    }
    lock(true);
    try {
      await apply(changes);
      remember(reverting ? [] : changes.map(c => ({ key: c.key, after: c.before, before: c.after })));
      toast.success(reverting ? '已撤销修正' : project ? '术语修正已保存' : '已更新编辑区，请保存稿件');
    } catch (e) { toast.error(e instanceof Error ? e.message : '请刷新后重试'); }
    finally { lock(false); }
  }
  function exportCopy() {
    const revised = new Map(fixes.map(r => [r.key, r.after]));
    const md = rows.map(r => {
      const text = revised.get(r.key) ?? r.text;
      return r.markdown ? r.markdown(text) : text;
    }).join('\n\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([md], { type: 'text/markdown;charset=utf-8' }));
    a.download = '术语修订副本.md'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  return <>
    <Button type="button" size="sm" variant="outline" className="shrink-0 text-xs" onClick={() => show(true)}>
      {error ? '术语检查失败' : audit ? '术语复核 · ' + flagged.length : '检查术语…'}
    </Button>
    <Sheet open={open} onOpenChange={show}>
      <SheetContent aria-describedby={undefined} className="w-full overflow-y-auto sm:max-w-xl">
        <SheetTitle>术语复核</SheetTitle>
        <p className="my-3 text-sm text-text-muted">{audit && ('全局 v' + audit.version + ' · 匹配 ' + audit.matched + ' 个词 · ' + flagged.length + ' 段待核对')}</p>
        {sent && <p>已发送，仅可导出独立修订副本。</p>}
        <div className="mb-4 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => { ignore([]); reload(n => n + 1); }}>重新检查</Button>
          {sent ? <Button size="sm" disabled={!fixes.length} onClick={exportCopy}>导出修订副本</Button> :
            <>{fixes.length > 0 && <Button size="sm" disabled={busy} onClick={() => void run(fixes)}>应用下列 {fixes.length} 段修正</Button>}
            {undo.length > 0 && <Button size="sm" variant="outline" disabled={busy} onClick={() => void run(undo, true)}>撤销上次修正</Button>}</>}
        </div>
        {audit && !fixes.length && flagged.length > 0 && <p className="mb-3 text-sm text-text-muted">以下仅提示人工核对，不会自动改写。</p>}
        {error ? '检查失败，请重新检查。' : !audit ? '检查中…' : flagged.length === 0 && '未发现其他待核对项。'}
        {flagged.map(({ key, row, id, issues, after }) => <section key={key} className="mb-3 break-words rounded-xl border border-border p-4 text-sm">
          <div className="mb-2 font-medium">{row.label || key}{row.manual && ' · 保护中，仅提示'}</div>
          <p className="text-text-muted">{row.source}</p><p className="my-2 whitespace-pre-wrap">{row.text}</p>
          <p className="font-medium text-warning">{issues.join(' / ')}</p>
          {after !== row.text && <p className="my-2 whitespace-pre-wrap rounded-lg bg-bg-inset p-3">{after}</p>}
          <div className="mt-3 flex flex-wrap gap-2">
            {locate && <Button size="sm" variant="outline" onClick={() => { show(false); setTimeout(() => locate(key), 250); }}>定位原句</Button>}
            {!sent && !row.manual && after !== row.text && <Button size="sm" disabled={busy} onClick={() => void run([{ key, before: row.text, after }])}>应用本段</Button>}
            <Button size="sm" variant="ghost" onClick={() => ignore(old => [...old, id])}>本次忽略</Button>
          </div>
        </section>)}
      </SheetContent>
    </Sheet>
  </>;
}
