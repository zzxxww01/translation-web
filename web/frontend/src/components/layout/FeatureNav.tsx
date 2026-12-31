import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { DeskReturn } from './DeskLinks';
import { useDeskOrigin } from './deskLinksRoute';
import { BookOpen, ChevronDown, ListChecks, Pin, Plus } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { NAV_ITEMS, type NavItem } from './navItems';

// 只在当前页面会话内记住讨论、音视频项目和 Agent 会话，常用项只保存基础路径。
const lastLocation = new Map<string, string>();
const tools: NavItem[] = [
  ...NAV_ITEMS.filter(item => item.path !== '/workbench'),
  { path: '/glossary', label: '术语库', icon: BookOpen, hint: '术语与规则' },
];
const defaults = ['/post', '/articles', '/slack', '/skills', '/tools'];
const storageKey = 'leaf.shortcuts.v2';

function readShortcuts(): string[] {
  try {
    const saved = localStorage.getItem(storageKey);
    const paths: unknown = JSON.parse(saved ?? localStorage.getItem('leaf.shortcuts.v1') ?? 'null');
    if (Array.isArray(paths) && paths.length > 0 && paths.length <= defaults.length
        && new Set(paths).size === paths.length && paths.every(path => tools.some(item => item.path === path))) {
      // Upgrade the old four-slot bar without displacing a personal shortcut.
      if (saved === null && !paths.includes('/tools') && paths.length < defaults.length) return [...paths, '/tools'];
      return paths;
    }
  } catch { /* 浏览器限制存储时使用默认入口。 */ }
  return defaults;
}

export function FeatureNav({ glossaryPath, atHome }: { glossaryPath: string; atHome: boolean }) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [paths, setPaths] = useState(readShortcuts);
  const { pathname, search } = useLocation();
  const origin = useDeskOrigin();
  const shortcuts = paths.map(path => tools.find(item => item.path === path)!);
  const others = tools.filter(item => !paths.includes(item.path));
  const current = others.find(item => item.path === pathname);

  useEffect(() => {
    // A one-off task link must not replace the user's last regular conversation or project.
    const params = new URLSearchParams(search);
    if (pathname === '/slack' && params.has('at') || pathname === '/media' && params.has('job')) return;
    if (tools.some(item => item.remember && pathname === item.path)) {
      lastLocation.set(pathname, pathname + search);
    }
  }, [pathname, search]);

  function update(next: string[]) {
    setPaths(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch { /* 禁用本地存储时仍可在当前页面调整。 */ }
  }

  function toggleMenu(next: boolean) {
    setOpen(next);
    if (next) setEditing(false);
  }

  function link({ path, label, icon: Icon, hint }: NavItem, compact: boolean) {
    const target = path === '/glossary' ? glossaryPath : path === pathname ? path : lastLocation.get(path) ?? path;
    return (
      <Link
        key={path}
        to={target}
        state={origin}
        onClick={() => setOpen(false)}
        aria-label={label}
        aria-current={path === pathname ? 'page' : undefined}
      >
        <Icon aria-hidden />
        {label}
        {!compact && <small>{hint}</small>}
      </Link>
    );
  }

  return (
    <nav className="leaf-shortcuts" aria-label="常用功能">
      <DeskReturn aria-label="回到工作台" className="leaf-home" aria-current={atHome ? 'page' : undefined}>
        <ListChecks aria-hidden />
        工作台
      </DeskReturn>
      {shortcuts.map(item => link(item, true))}
      <Popover open={open} onOpenChange={toggleMenu}>
        <PopoverTrigger asChild>
          <button type="button" aria-label="更多功能" data-current={current ? '' : undefined} title="更多功能">
            {current?.label ?? '更多'}
            <ChevronDown aria-hidden />
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" sideOffset={8} collisionPadding={8} aria-label={editing ? '管理常用' : '更多功能'} className="leaf-tools">
          {editing ? (
            <>
              <h2>管理常用</h2>
              <p aria-live="polite">{paths.length === defaults.length
                ? `已选 ${defaults.length} 项，先取消一项即可更换`
                : `按选择顺序显示，最多 ${defaults.length} 项`}</p>
              <div className="leaf-choices">
                {tools.map(({ path, label, icon: Icon }) => {
                  const position = paths.indexOf(path);
                  const pinned = position >= 0;
                  return (
                    <button
                      key={path}
                      type="button"
                      aria-label={label}
                      aria-pressed={pinned}
                      disabled={pinned ? paths.length === 1 : paths.length === defaults.length}
                      onClick={() => update(pinned ? paths.filter(p => p !== path) : [...paths, path])}
                    >
                      <Icon aria-hidden />
                      {label}
                      {pinned ? <b aria-hidden>{position + 1}</b> : <Plus aria-hidden />}
                    </button>
                  );
                })}
              </div>
              <footer>
                <button type="button" aria-label="恢复默认" onClick={() => update(defaults)}>恢复默认</button>
                <button type="button" aria-label="完成" onClick={() => setOpen(false)}>完成</button>
              </footer>
            </>
          ) : (
            <>
              <nav aria-label="更多工具">{others.map(item => link(item, false))}</nav>
              <button type="button" className="leaf-manage" aria-label="管理常用" onClick={() => setEditing(true)}>
                <Pin aria-hidden />管理常用
              </button>
            </>
          )}
        </PopoverContent>
      </Popover>
    </nav>
  );
}

export type FeatureTab = 'document' | 'substack' | 'post' | 'wechat' | 'slack' | 'glossary' | 'tools' | 'skills';
