import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Send, Square } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { sendMessage, skillsApi } from '../api';
import type { Harness } from '../harness';
import { filterCommands, pickAction, slashQuery } from '../slash';
import type { Agent, RunStatus, SlashCommand } from '../types';
import { droppedFiles, isSendKey, pastedFiles, SEND_HINT } from '../input';
import { clearDraft, loadDraftFiles, loadDraftText, saveDraftFiles, saveDraftText } from '../drafts';
import { AttachmentPicker } from './AttachmentChips';
import { SlashMenu } from './SlashMenu';

interface ComposerProps {
  runId: string;
  agent: Agent;
  /** 决定 / 菜单里有哪些指令；不传（旧调用方）就不弹菜单 */
  harness?: Harness;
  /** 菜单里 /model、/effort 后面显示的当前值 */
  settings?: { model?: string | null; effort?: string | null };
  status: RunStatus | null;
  hasPendingQuestion: boolean;
  /** 停住没发出去的挂起消息条数：这时发新消息会把它们放在前面一起发 */
  pausedHeld?: number;
  maxUploadMb: number;
  /** 输入框上方的一行提示（比如「在等你确认」），不另占一整条横幅 */
  notice?: ReactNode;
}

const MAX_HEIGHT = 200;

/**
 * 对话底部的输入框。agent 在干活时发的话先挂起，这一轮结束后自动发；
 * 挂起的消息在对话末尾可以改、删，要马上发就点它上面的「立即发送」。
 */
export function Composer({ runId, agent, harness, settings, status, hasPendingQuestion, pausedHeld = 0, maxUploadMb, notice }: ComposerProps) {
  // 切走再切回来（组件按对话 ID 重新挂载）时恢复没发出去的草稿
  const [message, setMessage] = useState(() => loadDraftText(runId));
  const [files, setFiles] = useState<File[]>(() => loadDraftFiles(runId));
  const [progress, setProgress] = useState<number | null>(null);
  const [stopping, setStopping] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const active = status === 'running' || status === 'waiting';
  const queued = status === 'queued';
  // 有提问挂着时输入的话是回答，直接发
  const holdable = (active || queued) && !hasPendingQuestion;
  const tooLarge = files.find(file => file.size > maxUploadMb * 1024 * 1024);
  const canSend = (message.trim() || files.length > 0) && !tooLarge && progress === null;

  // 打 / 弹出指令菜单（清单来自服务端，和后端分派是同一份）
  const { data: commandData } = useQuery({
    queryKey: ['skills', 'commands', harness],
    queryFn: () => skillsApi.commands(harness!),
    enabled: Boolean(harness),
    staleTime: 5 * 60_000,
  });
  const [menuIndex, setMenuIndex] = useState(0);
  const [menuClosed, setMenuClosed] = useState(false);
  const query = files.length === 0 && !hasPendingQuestion ? slashQuery(message) : null;
  const matches = useMemo(
    () => (query === null ? [] : filterCommands(commandData?.commands ?? [], query)),
    [commandData, query],
  );
  const menuOpen = matches.length > 0 && !menuClosed;
  const current: Record<string, string> = {
    '/model': settings?.model || '默认',
    ...(harness === 'claude' || harness === 'codex' ? { '/effort': settings?.effort || '默认' } : {}),
  };

  // 输入框随内容长高，最多 MAX_HEIGHT，再多就滚动
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, [message]);

  useEffect(() => saveDraftText(runId, message), [runId, message]);
  useEffect(() => saveDraftFiles(runId, files), [runId, files]);

  const send = async (mode: 'queue' | 'now', text = message) => {
    if (!(text.trim() || files.length > 0) || tooLarge || progress !== null) return;
    setProgress(files.length ? 0 : 100);
    try {
      await sendMessage(runId, { message: text, files, mode }, setProgress);
      // 发送途中切走了组件已卸载，下面的 setState 不生效：草稿要直接清掉
      clearDraft(runId);
      setMessage('');
      setFiles([]);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '发送失败');
    } finally {
      setProgress(null);
    }
  };

  const pick = (command: SlashCommand) => {
    if (pickAction(command) === 'insert') {
      setMessage(`${command.name} `);
      setMenuClosed(true);
      textareaRef.current?.focus();
      return;
    }
    // 页面指令服务端什么状态下都立刻回答；/compact 这类交给 CLI 的，agent 在干活就等这一轮结束
    void send(holdable && command.route === 'cli' ? 'queue' : 'now', command.name);
  };

  const stop = async () => {
    setStopping(true);
    try {
      await skillsApi.interrupt(runId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '停止失败');
    } finally {
      setStopping(false);
    }
  };

  const placeholder = hasPendingQuestion
    ? '也可以直接在这里写字回答上面的问题'
    : holdable
      ? `${agent.title}在干活，发的话等这一轮结束再发；输入 / 看指令（查看类立刻回答）`
      : pausedHeld > 0
        ? `发新消息时，上面没发出去的 ${pausedHeld} 条会放在前面一起发`
        : status === 'error'
          ? '发一条消息（比如「继续」）从断点接着做'
          : `回复${agent.title}，或者交代下一步${harness ? '；输入 / 看指令' : ''}`;
  const sending = progress === null ? null : progress < 100 ? `上传 ${progress}%` : '发送中…';

  return (
    <div className="shrink-0 border-t border-border-subtle bg-white px-3 py-2 sm:px-4">
      <div
        className="mx-auto max-w-4xl"
        onDragOver={event => event.preventDefault()}
        onDrop={event => {
          const dropped = droppedFiles(event);
          if (dropped.length && progress === null) setFiles(current => [...current, ...dropped]);
        }}
      >
        {notice && <div className="mb-1.5 text-xs">{notice}</div>}
        <div className="relative rounded-xl border border-border bg-white transition-colors focus-within:border-primary-300">
          {menuOpen && (
            <SlashMenu
              commands={matches}
              active={Math.min(menuIndex, matches.length - 1)}
              onPick={pick}
              onHover={setMenuIndex}
              current={current}
            />
          )}
          <textarea
            ref={textareaRef}
            rows={1}
            value={message}
            onChange={event => {
              setMessage(event.target.value);
              setMenuIndex(0);
              if (!event.target.value.startsWith('/')) setMenuClosed(false);
            }}
            onKeyDown={event => {
              if (menuOpen && !event.nativeEvent.isComposing) {
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                  event.preventDefault();
                  const step = event.key === 'ArrowDown' ? 1 : -1;
                  setMenuIndex(index => (index + step + matches.length) % matches.length);
                  return;
                }
                if (event.key === 'Tab' || (event.key === 'Enter' && !event.shiftKey)) {
                  event.preventDefault();
                  pick(matches[Math.min(menuIndex, matches.length - 1)]);
                  return;
                }
                if (event.key === 'Escape') {
                  event.preventDefault();
                  setMenuClosed(true);
                  return;
                }
              }
              if (!isSendKey(event)) return;
              event.preventDefault();
              void send(holdable ? 'queue' : 'now');
            }}
            onPaste={event => {
              const pasted = pastedFiles(event);
              if (pasted.length && progress === null) setFiles(current => [...current, ...pasted]);
            }}
            placeholder={placeholder}
            aria-label="回复"
            className="block w-full resize-none bg-transparent px-3 pt-2.5 text-sm leading-relaxed text-text-primary outline-none placeholder:text-text-muted"
            style={{ maxHeight: MAX_HEIGHT }}
          />
          <div className="flex flex-wrap items-center justify-between gap-2 px-1.5 pb-1.5">
            <AttachmentPicker files={files} onChange={setFiles} disabled={progress !== null} compact />
            <div className="ml-auto flex items-center gap-1.5">
              {tooLarge && <span className="text-xs text-error">{tooLarge.name} 超过 {maxUploadMb} MB</span>}
              {SEND_HINT && !holdable && <span className="hidden text-xs text-text-muted md:inline">{SEND_HINT}</span>}
              {(active || queued) && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={stop}
                  disabled={stopping}
                  title={queued ? '不排了，消息留在记录里' : '让它停下来，之后发消息可以接着做'}
                >
                  <Square /> {stopping ? '停止中…' : queued ? '取消排队' : '停止'}
                </Button>
              )}
              <Button
                size="sm"
                onClick={() => void send(holdable ? 'queue' : 'now')}
                disabled={!canSend}
                title={holdable ? '这一轮结束后自动发；要马上发，点待发消息上的「立即发送」' : SEND_HINT || '发送'}
              >
                <Send /> {sending ?? '发送'}
              </Button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
