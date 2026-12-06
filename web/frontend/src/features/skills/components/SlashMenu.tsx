import { useEffect, useRef } from 'react';
import { cn } from '@/lib/utils';
import type { SlashCommand } from '../types';

/** 输入框上方的指令菜单：方向键选，Enter / Tab 确认，Esc 关掉。 */
export function SlashMenu({ commands, active, onPick, onHover, current }: {
  commands: SlashCommand[];
  active: number;
  onPick: (command: SlashCommand) => void;
  onHover: (index: number) => void;
  /** 指令后面显示的当前值（/model、/effort） */
  current: Record<string, string>;
}) {
  const listRef = useRef<HTMLUListElement>(null);
  useEffect(() => {
    listRef.current?.children[active]?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);
  return (
    <ul
      ref={listRef}
      role="listbox"
      aria-label="指令"
      className="absolute bottom-full left-0 right-0 z-20 mb-1.5 max-h-64 overflow-y-auto rounded-lg border border-border bg-white py-1 shadow-lg"
    >
      {commands.map((command, index) => (
        <li
          key={command.name}
          role="option"
          aria-selected={index === active}
          onMouseEnter={() => onHover(index)}
          // mousedown 而不是 click：不让输入框先失焦
          onMouseDown={event => {
            event.preventDefault();
            onPick(command);
          }}
          className={cn(
            'flex cursor-pointer items-baseline gap-3 px-3 py-1.5 text-xs',
            index === active ? 'bg-primary-50' : 'hover:bg-ink-wash',
          )}
        >
          <span className="shrink-0 font-mono font-medium text-text-primary">{command.name}</span>
          <span className="min-w-0 flex-1 truncate text-text-muted">{command.description}</span>
          {current[command.name] && (
            <span className="shrink-0 text-[11px] text-primary-600">当前：{current[command.name]}</span>
          )}
          {command.route === 'skill' && <span className="shrink-0 text-[11px] text-text-muted">skill</span>}
        </li>
      ))}
    </ul>
  );
}
