import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { BookOpen, ChevronDown, History, LayoutGrid } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { NAV_GROUPS, NAV_ITEMS, SLACK_ITEM, isClassicDesk, type NavItem } from './navItems';

// 仅在本页会话内记住上次看的讨论、音视频项目和 Agent 会话。
const lastLocation = new Map<string, string>();

const classicPath = '/workbench?classic=1';

export function FeatureNav({ glossaryPath }: { glossaryPath: string }) {
  const [open, setOpen] = useState(false);
  const { pathname, search } = useLocation();
  const classic = pathname === '/workbench' && isClassicDesk(new URLSearchParams(search));
  const current = classic ? classicPath : NAV_ITEMS.find(item => item.remember && pathname === item.path)?.path;
  useEffect(() => {
    if (current) lastLocation.set(current, pathname + search);
  }, [current, pathname, search]);

  const library: NavItem[] = [
    SLACK_ITEM,
    { path: glossaryPath, label: '术语库', icon: BookOpen, hint: '术语与规则' },
    { path: classicPath, label: '原工作台', icon: History, hint: '旧项目与记录' },
  ];
  const groups = [...NAV_GROUPS, { label: '资料与记录', items: library }];

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" className="leaf-launch" aria-label="翻译与工具" title="翻译与工具">
          <LayoutGrid aria-hidden />
          <span>翻译与工具</span>
          <ChevronDown aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" sideOffset={9} collisionPadding={10} aria-label="翻译与工具" className="leaf-tools">
        <nav aria-label="主要功能">
          {groups.map(group => (
            <section key={group.label}>
              <h2>{group.label}</h2>
              <div>
                {group.items.map(({ path, label, icon: Icon, hint }) => (
                  <Link
                    key={path}
                    to={path === current ? path : lastLocation.get(path) ?? path}
                    onClick={() => setOpen(false)}
                    aria-label={label}
                    aria-current={(path === classicPath ? classic : path.split('?')[0] === pathname) ? 'page' : undefined}
                  >
                    <Icon aria-hidden />
                    <strong>{label}</strong>
                    <small>{hint}</small>
                  </Link>
                ))}
              </div>
            </section>
          ))}
        </nav>
      </PopoverContent>
    </Popover>
  );
}

export type FeatureTab = 'document' | 'substack' | 'post' | 'wechat' | 'slack' | 'glossary' | 'tools' | 'skills';
