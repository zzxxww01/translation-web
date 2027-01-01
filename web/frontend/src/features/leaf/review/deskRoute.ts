import { useLayoutEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { groups, kindOrder, type Group, type WorkFilter } from './taskGroups';
import type { ReviewBatch } from './Agenda';
import type { ArchiveKind, Output } from './api';

export const outputPanel = (id: string, version: string, output: Output) =>
  ['result', id, version, output.key, output.project, output.job].join(':');

export type Filter = Group | 'all' | 'mine' | 'history';
type View = {
  category: Filter;
  collection?: 'social';
  edition?: ArchiveKind;
  year?: string;
  kind: WorkFilter;
  direct: boolean;
  query: string;
  selectedType: string;
  beforeSearch: string;
  issue: string;
  collapsed: Group[];
};
const categories: Filter[] = ['mine', 'all', 'history', ...groups];
const editions: ArchiveKind[] = ['translated', 'saved', 'restored', 'library'];
const kinds: WorkFilter[] = ['any', 'handled', ...kindOrder];

// Only stable routing choices belong in URLs. In particular, don't put Slack searches,
// edited replies, or draft titles in links, referrer headers, or server logs.
export function useAgendaView() {
  const { state, search, pathname, key } = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(search);
  const edition = params.get('list') === 'history' && params.get('work') === 'article'
    ? editions.find(k => k === params.get('edition')) : undefined;
  const yearParam = params.get('year');
  const view: View = {
    category: categories.find(k => k === params.get('list')) ?? 'mine',
    collection: params.get('list') === 'history' && params.get('collection') === 'social' &&
      [null, 'post', 'media'].includes(params.get('work')) ? 'social' : undefined,
    kind: kinds.find(k => k === params.get('work')) ?? 'any',
    edition,
    year: edition === 'library' && yearParam && /^\d{4}$/.test(yearParam) ? yearParam : undefined,
    direct: params.get('direct') === '1',
    query: state?.filters?.query ?? '',
    selectedType: state?.filters?.selectedType ?? '',
    beforeSearch: state?.filters?.beforeSearch ?? '',
    issue: state?.filters?.issue ?? '',
    collapsed: state?.filters?.collapsed ?? [],
  };

  function filterBy(patch: Partial<View>, replace = false) {
    const { category, kind, direct, edition, collection, year, ...filters } = { ...view, collapsed: [], ...patch };
    const next = new URLSearchParams();
    if (category !== 'mine') next.set('list', category);
    if (kind !== 'any') next.set('work', kind);
    if (category === 'history' && kind === 'article' && edition) {
      next.set('edition', edition);
      if (edition === 'library' && year) next.set('year', year);
    }
    if (category === 'history' && collection === 'social' && ['any', 'post', 'media'].includes(kind))
      next.set('collection', collection);
    if (direct) next.set('direct', '1');
    void navigate({ pathname, search: next.toString() }, {
      replace, state: { filters, ...('collapsed' in patch ? { scrollKey: state?.scrollKey || key } : {}) },
      flushSync: 'query' in patch,
    });
  }
  return { ...view, filterBy };
}

export function useDeskPanel(token: string) {
  const { state, key, pathname, search } = useLocation();
  const navigate = useNavigate();
  const expanded = state?.panel === token;
  function toggle() {
    void navigate({ pathname, search }, {
      replace: true, state: { ...state, panel: expanded ? '' : token, scrollKey: state?.scrollKey ?? key },
    });
  }
  return { expanded, toggle };
}

// Opening a row near the bottom should show its content immediately. Only scroll
// the list, never the page or the embedded article's own reading position.
export function usePanelPosition<T extends HTMLElement>(open: boolean) {
  const ref = useRef<T>(null);
  useLayoutEffect(() => {
    const row = ref.current;
    const list = row?.closest<HTMLElement>('.ag-list');
    if (!open || !row || !list) return;
    const offset = row.getBoundingClientRect().top - list.getBoundingClientRect().top;
    const banner = list.querySelector<HTMLElement>('.wk-recent')?.offsetHeight ?? 0;
    if (offset < banner || offset > list.clientHeight * 0.32) list.scrollTop += offset - banner - 6;
  }, [open]);
  return ref;
}

export function useReviewRoute() {
  const { state, pathname, search } = useLocation();
  const navigate = useNavigate();
  const here = useRef(true);
  useLayoutEffect(() => {
    here.current = true;
    return () => { here.current = false; };
  }, []);
  const params = new URLSearchParams(search);
  const selection = params.get('review') || undefined;
  const batch: ReviewBatch | undefined = state?.batch;
  function select(id?: string, scope?: ReviewBatch) {
    // A slow save/copy may finish after the user has already returned to the desk.
    if (!here.current || id === selection) return;
    if (!id && params.get('mode') === 'compare') {
      const from = state?.fromDesk;
      const target = new URLSearchParams(from?.search ?? search);
      target.delete('mode');
      if (selection) target.set('review', selection);
      void navigate({ pathname, search: target.toString() }, { replace: true, state: from?.state });
      return;
    }
    if (!id && state?.fromList) {
      void navigate(-1);
      return;
    }
    if (id) params.set('review', id);
    else params.delete('review');
    void navigate({ pathname, search: params.toString() }, {
      replace: !!selection,
      state: {
        filters: state?.filters,
        fromList: !!id && (!selection || state?.fromList),
        batch: scope ?? (id && batch?.ids.has(id) ? batch : undefined),
      },
    });
  }
  return { selection, select, batch };
}

type Position = { top: number; anchor?: string; offset?: number; menuTop?: number };
const positions = new WeakMap<QueryClient, Map<string, Position>>();
const rowId = (row: HTMLElement) => row.dataset.task || row.dataset.follow || row.dataset.report;

export function useListPosition() {
  const ref = useRef<HTMLDivElement>(null);
  const client = useQueryClient();
  const location = useLocation();
  const key: string = location.state?.scrollKey ?? location.key;
  useLayoutEffect(() => {
    const list = ref.current;
    if (!list) return;
    const memory = positions.get(client) ?? new Map<string, Position>();
    positions.set(client, memory);
    const menu = list.querySelector<HTMLElement>('.wk-menu');
    const rows = () => Array.from(list.querySelectorAll<HTMLElement>('[data-task],[data-follow],[data-report]'));
    const previous = memory.get(key);
    list.scrollTop = previous?.top ?? 0;
    if (menu && previous) menu.scrollTop = previous.menuTop ?? 0;
    const target = previous?.anchor && rows().find(row => rowId(row) === previous.anchor);
    if (target && previous.offset !== undefined) {
      // Preserve the clicked row even if the board reordered while its project was open.
      list.scrollTop += target.getBoundingClientRect().top - list.getBoundingClientRect().top - previous.offset;
      target.querySelector<HTMLElement>('button:not(:disabled),a')?.focus({ preventScroll: true });
    }
    let clicked: HTMLElement | null = null;
    const remember = (event: Event) => {
      if (event.target instanceof Element) clicked = event.target.closest('[data-task],[data-follow],[data-report]');
    };
    list.addEventListener('click', remember, true);
    return () => {
      list.removeEventListener('click', remember, true);
      const pos: Position = { top: list.scrollTop, menuTop: menu?.scrollTop };
      if (clicked && list.contains(clicked)) {
        const rect = clicked.getBoundingClientRect();
        const frame = list.getBoundingClientRect();
        if (rect.bottom > frame.top && rect.top < frame.bottom) {
          pos.anchor = rowId(clicked);
          pos.offset = rect.top - frame.top;
        }
      }
      memory.set(key, pos);
      if (memory.size > 40) memory.delete(memory.keys().next().value!);
    };
  }, [key, client]);
  return ref;
}
