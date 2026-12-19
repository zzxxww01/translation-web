// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it, vi } from 'vitest';
import { TermCheck } from './TermCheck';

vi.mock('@/shared/api/client', () => ({
  apiClient: { post: vi.fn().mockResolvedValue({
    version: 5, matched: 1,
    rows: [{ key: 'a', after: '10 MW', issues: ['兆瓦 → MW'] }, { key: 'b', after: '20 MW', issues: ['兆瓦 → MW'] }],
  }) },
}));

describe('术语复核', () => {
  it('protects manual edits and only applies previewed changes', async () => {
    const apply = vi.fn();
    const el = document.createElement('div');
    document.body.append(el);
    const root = createRoot(el);
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    const button = (name: string) => Array.from(document.querySelectorAll('button')).find(b => b.textContent === name)!;
    try {
      await act(async () => root.render(<TermCheck rows={[{ key: 'a', text: '10兆瓦', source: '10MW' },
      { key: 'b', text: '20兆瓦', source: '20MW', manual: true }]} apply={apply} />));
      await act(async () => { await new Promise(r => setTimeout(r, 720)); });
      await act(async () => button('术语复核 · 2').click());
      expect(document.body.textContent).toContain('保护中');
      await act(async () => button('应用下列 1 段修正').click());
      expect(apply).toHaveBeenCalledWith([{ key: 'a', before: '10兆瓦', after: '10 MW' }]);
    } finally {
      await act(async () => root.unmount());
      el.remove();
      vi.unstubAllGlobals();
    }
  });
});
