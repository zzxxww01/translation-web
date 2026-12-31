import type { MouseEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { isClassicDesk } from './navItems';

// Only internal links may carry a return point. No draft text or return URL in the query string.
export function useDeskOrigin() {
  const { search, state, key, pathname } = useLocation();
  if (pathname !== '/workbench' && pathname !== '/') return undefined;
  if (isClassicDesk(new URLSearchParams(search))) return undefined;
  return { fromDesk: { search, state: { ...state, scrollKey: state?.scrollKey || key } } };
}

export function useDeskReturn() {
  const { state, pathname, search } = useLocation();
  const navigate = useNavigate();
  const current = new URLSearchParams(search);
  const reader = pathname === '/workbench' && current.has('review') && state?.fromList;
  current.delete('review');
  const from = state?.fromDesk || (reader && { search: current.toString() });
  const params = new URLSearchParams(from?.search);
  const contextual = !!from && !isClassicDesk(params);
  // The previous entry is always the desk. Child view changes retain the state only on replace.
  // Keep a normal href for open-in-new-tab, keyboard and copy-link gestures.
  function back(event: MouseEvent<HTMLAnchorElement>) {
    if (event.defaultPrevented || event.button || event.altKey || event.metaKey || event.shiftKey || event.ctrlKey ||
        window.history.state?.idx === 0) return;
    event.preventDefault();
    void navigate(-1);
  }
  return {
    contextual,
    link: contextual
      ? { to: '/workbench' + (params.size ? '?' + params : ''), onClick: back, state: from.state }
      : { to: '/workbench' },
  };
}
