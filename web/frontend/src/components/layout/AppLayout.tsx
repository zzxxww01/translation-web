import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Outlet, useLocation, useSearchParams } from 'react-router-dom';
import { DeskReturn } from './DeskLinks';
import { ChevronRight } from 'lucide-react';
import { FeatureNav } from './FeatureNav';
import { NAV_ITEMS, isClassicDesk } from './navItems';
import { useDocumentStore } from '@/shared/stores';
import { HeaderSlotContext } from './headerSlotContext';
import { GlobalTaskIndicator } from './GlobalTaskIndicator';

export function AppLayout() {
  const { pathname, search } = useLocation();
  const [params] = useSearchParams();
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const immersive = params.get('immersive') === '1' || params.get('mode') === 'immersive';
  const articleEditor = /^\/articles\/[^/]+/.test(pathname);
  const isDocument = pathname.startsWith('/document');
  const isGlossary = pathname === '/glossary';
  const isProject = pathname === '/workbench' && isClassicDesk(params);
  const label = isGlossary ? '术语库'
    : isDocument ? '长文翻译'
    : isProject ? '项目详情'
    : NAV_ITEMS.find(item => pathname.startsWith(item.path))?.label;
  const bar = useRef<HTMLDivElement>(null);
  // Keep the navigation on the viewport axis even when page actions change width.
  useLayoutEffect(() => {
    const el = bar.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const [left, nav, right] = Array.from(el.children);
    const observer = new ResizeObserver(() => {
      const style = getComputedStyle(el);
      const space = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const side = Math.max(left.getBoundingClientRect().width, right.getBoundingClientRect().width);
      el.toggleAttribute('data-stacked', space < nav.getBoundingClientRect().width + 2 * (side + parseFloat(style.columnGap)));
    });
    [el, left, nav, right].forEach(child => observer.observe(child));
    return () => observer.disconnect();
  }, [articleEditor, immersive]);
  const atHome = pathname === '/workbench' && !isProject;
  const showCrumb = isDocument || isProject;
  useEffect(() => {
    document.title = label ? `${label} · Leaf` : 'Leaf';
  }, [label]);

  const currentProjectId = useDocumentStore(state => state.currentProject?.id);
  const projectId = isDocument ? currentProjectId : pathname.match(/^\/confirmation\/([^/]+)/)?.[1];
  const glossary = new URLSearchParams({ from: pathname + search });
  if (projectId) {
    glossary.set('projectId', projectId);
    glossary.set('scope', 'project');
  }

  return (
    <HeaderSlotContext.Provider value={slot}>
      <div className="paper-grain leaf-shell relative flex h-dvh flex-col overflow-hidden bg-background">
        {!immersive && !articleEditor && (
          <header className="leaf-masthead sticky top-0 z-40 border-b">
            <div className="leaf-bar" ref={bar}>
              <div className="leaf-location">
                <DeskReturn aria-label="Leaf 首页" title="回到工作台" className="leaf-wordmark">Leaf</DeskReturn>
                {showCrumb && (
                  <>
                    <ChevronRight className="leaf-crumb" aria-hidden />
                    <span className="truncate">{label}</span>
                  </>
                )}
              </div>
              <FeatureNav atHome={atHome} glossaryPath={isGlossary ? pathname + search : '/glossary?' + glossary} />
              <div className="leaf-actions">
                <div ref={setSlot} className="flex min-w-0 items-center justify-end gap-2 empty:hidden" />
                <GlobalTaskIndicator />
              </div>
            </div>
          </header>
        )}
        <main className="relative z-10 flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>
    </HeaderSlotContext.Provider>
  );
}
