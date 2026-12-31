import { TermCheck } from '@/features/glossary/TermCheck';
import { WechatArticle } from '@/features/wechat/WechatArticle';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useBlocker, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { DeskReturn } from '@/components/layout/DeskLinks';
import { useDeskReturn } from '@/components/layout/deskLinksRoute';
import { useQueryClient } from '@tanstack/react-query';
import { ClipboardCopy, Download, ExternalLink, FileText, Minimize2, Newspaper, RefreshCw, Star } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { harnessLabel } from '@/features/skills/harness';
import { skillsApi } from '@/features/skills/api';
import { ApiErrorWrapper } from '@/shared/api/client';
import { isUnauthorized } from '@/features/skills/hooks';
import type { RunMeta } from '@/features/skills/types';
import { articlesApi, downloadText, type ExportResult } from '../api';
import { articleKeys, useClaudeRun, useWorkbench } from '../hooks';
import { saveAgentChoice, type AgentChoice } from '../lib/agentChoice';
import { AlignmentTooLow, importClaudeTrack, startClaudeTrack } from '../lib/claude';
import { flushEdits, unsavedEdits } from '../lib/edits';
import { copyForWechat, copyFullText, printAsPdf, sendToWechatEditor } from '../lib/exporting';
import { editHistory, undoShortcut } from '../lib/history';
import { linkCount } from '../lib/inline';
import { loadCollapsed, PANES, saveCollapsed, togglePane, type Collapsed } from '../lib/panes';
import { sectionsWithMissing } from '../lib/tracks';
import { articleImages, COVER_KEY } from '../lib/images';
import { FOCUS_RING, MEASURE, onTabKeys, STROKE } from '../lib/ui';
import { buildVersions, defaultCompare, pickPrimary, runActive, type ImportProblem, type VersionAction, type VersionView } from '../lib/versions';
import type { PaneId, Workbench as WorkbenchData, WorkbenchRow } from '../types';
import { ChangesDrawer, type ChangesTarget } from './ChangesDrawer';
import { ColumnMenu, type MenuItem } from './ColumnMenu';
import { CompareEmpty } from './CompareEmpty';
import { ImageGallery, ImageViewer } from './ImageViewer';
import { PaneGrid, type PaneColumn } from './PaneGrid';
import { SaveStatus } from './SaveStatus';
import { StatusLine } from './StatusLine';
import { TrackDrawer, type DrawerState } from './TrackDrawer';
import { SlackSourceLink } from '@/features/document/components/SlackSourceLink';
import { AddAgentPopover, RetranslatePopover } from './TranslatePopovers';
import { ModelSelector } from '@/components/ModelSelector';
import { IconAction, PlainLine, VersionName } from './VersionHeader';
import { AddVersionButton, VersionTabs } from './VersionTabs';
import { WorkbenchTopBar } from './WorkbenchTopBar';
import { loadWebModel, saveWebModel } from '../lib/webModel';
import { confirmAction } from '@/shared/ui/confirm';

function useIsMobile(): boolean {
  const query = '(max-width: 767px)';
  const [mobile, setMobile] = useState(() => typeof window !== 'undefined' && window.matchMedia?.(query)?.matches);
  useEffect(() => {
    const list = window.matchMedia?.(query);
    if (!list) return;
    const update = () => setMobile(list.matches);
    list.addEventListener('change', update);
    return () => list.removeEventListener('change', update);
  }, []);
  return Boolean(mobile);
}

/** 焦点在输入框或弹框里：快捷键交给它们自己 */
function typingOrDialog(target: EventTarget | null): boolean {
  return target instanceof HTMLElement
    && (target.isContentEditable || Boolean(target.closest('input, textarea, select, [role="dialog"], [role="menu"]')));
}

/**
 * 沉浸模式：窗口里只留三栏（顶部导航和顶栏都收起，导航靠 AppLayout 认 ?immersive=1）。
 * 不请求浏览器全屏：用户要保留浏览器标签页。不在编辑、没有弹出层时按 Esc 退出。
 */
function useImmersive() {
  const { state } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const immersive = searchParams.get('immersive') === '1';
  const setParam = useCallback((on: boolean) => setSearchParams(current => {
    const next = new URLSearchParams(current);
    if (on) next.set('immersive', '1');
    else next.delete('immersive');
    return next;
  }, { replace: true, state }), [setSearchParams, state]);
  const enter = useCallback(() => setParam(true), [setParam]);
  const exit = useCallback(() => setParam(false), [setParam]);

  useEffect(() => {
    if (!immersive) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || typingOrDialog(event.target)) return;
      if (document.body.querySelector('[data-radix-popper-content-wrapper], [role="dialog"]')) return; // 先关弹出层
      exit();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [immersive, exit]);

  return { immersive, enter, exit };
}

function isQaBlocked(error: unknown): boolean {
  return error instanceof Error && error.message.includes('QA');
}

interface WorkbenchProps {
  projectId: string;
  onShowList?: () => void;
}

export function Workbench({ projectId, onShowList }: WorkbenchProps) {
  const query = useWorkbench(projectId);
  const { contextual } = useDeskReturn();
  if (query.isPending) {
    return <div className="flex h-full items-center justify-center text-sm text-text-muted">读取文章…</div>;
  }
  // 只有一次都没读到才显示错误页；后台刷新失败时留着现有内容（编辑框和草稿不能丢）
  if (!query.data) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-sm text-text-muted">
        <p>打不开这篇文章：{query.error?.message ?? '未知错误'}</p>
        {contextual && <DeskReturn className="text-primary-700 underline" />}
        <Link to="/articles" className="text-primary-700 underline">回到文章列表</Link>
      </div>
    );
  }
  return <WorkbenchView key={projectId} data={query.data} onShowList={onShowList} />;
}

function SaveOnReturn() {
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    currentLocation.pathname !== nextLocation.pathname && unsavedEdits.any());
  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    let cancelled = false;
    void flushEdits().then(saved => {
      if (cancelled) return;
      if (saved || window.confirm('有段落还没保存，离开会丢失修改。仍要离开吗？')) blocker.proceed();
      else blocker.reset();
    });
    return () => { cancelled = true; };
  }, [blocker]);
  return null;
}

function WorkbenchView({ data, onShowList }: { data: WorkbenchData; onShowList?: () => void }) {
  const { project, rows } = data;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const { immersive, enter: enterImmersive, exit: exitImmersive } = useImmersive();
  const { contextual } = useDeskReturn();
  const [collapsed, setCollapsed] = useState<Collapsed>(() => contextual
    ? { source: false, main: false, compare: true } : loadCollapsed());
  const [mobilePane, setMobilePane] = useState<PaneId>('main');
  const [compareId, setCompareId] = useState<string | null>(null);
  const [drawer, setDrawer] = useState<DrawerState>(null);
  const [changes, setChanges] = useState<ChangesTarget | null>(null);
  const [importProblem, setImportProblem] = useState<ImportProblem | null>(null);
  const [busy, setBusy] = useState(false);
  const agentStartLock = useRef(false);
  const [saving, setSaving] = useState(false);
  const [markBusy, setMarkBusy] = useState(false);
  const [sentBusy, setSentBusy] = useState(false);
  const [readingJump, setReadingJump] = useState(0);
  const [galleryOpen, setGalleryOpen] = useState(false);
  /** 正在看大图的是第几张；null = 没在看 */
  const [viewing, setViewing] = useState<number | null>(null);
  const [focusImage, setFocusImage] = useState<{ key: string; seq: number } | null>(null);
  const markLock = useRef(false);
  const importTried = useRef<string | null>(null);
  /** 这个任务又跑过一轮：再次空闲时要重新导入（即使上次导入的就是它） */
  const reimport = useRef<string | null>(null);
  const forceLock = useRef(false);
  const [startError, setStartError] = useState<string | null>(null);

  const claudeRun = useClaudeRun(project.claude_run_id);
  const run = claudeRun.data ?? undefined;
  const needsLogin = Boolean(project.claude_run_id) && isUnauthorized(claudeRun.error);
  const { versions, addable } = useMemo(
    () => buildVersions({ data, run, needsLogin, importProblem }), [data, run, needsLogin, importProblem]);
  const primary = pickPrimary(versions, project.primary);
  const others = versions.filter(version => version.id !== primary.id);
  const compare = others.find(version => version.id === compareId) ?? defaultCompare(versions, primary, run);
  const title = project.title_translation || primary.variant?.title_translation || project.title;
  const stopping = run && runActive(run) ? harnessLabel(run.harness) : null;
  const images = articleImages(rows, project.cover_image, row => primary.text(row) || row.source);
  const openImage = (key: string) => {
    const index = images.findIndex(image => image.key === key);
    if (index >= 0) setViewing(index);
  };
  /** 关掉大图和图片一览，三栏滚到这张图 */
  const locateImage = (key: string) => {
    setViewing(null);
    setGalleryOpen(false);
    setFocusImage(current => ({ key, seq: (current?.seq ?? 0) + 1 }));
  };
  const words = useMemo(() => rows.reduce(
    (count, row) => (row.kind === 'image' ? count : count + (row.source.match(/[A-Za-z0-9][A-Za-z0-9'’.-]*/g)?.length ?? 0)), 0), [rows]);
  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: articleKeys.workbench(project.id) }),
    [queryClient, project.id],
  );

  // 离开页面时还有没存下的修改就提醒
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (!unsavedEdits.any()) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, []);

  const importRun = useCallback(async (target: RunMeta, force: boolean) => {
    try {
      await importClaudeTrack(project.id, target, force);
      setImportProblem(null);
      await refresh();
    } catch (error) {
      setImportProblem({ runId: target.id, alignment: error instanceof AlignmentTooLow,
        message: error instanceof Error ? error.message : '导入失败' });
    }
  }, [project.id, refresh]);

  // Agent 一轮结束、不是在等你确认、还没导入：自动取回 zh.md 导入（每个任务只自动试一次）
  useEffect(() => {
    if (!run || run.status !== 'idle' || run.awaiting_reply || importTried.current === run.id) return;
    if (reimport.current !== run.id && data.variants.some(variant => variant.import?.run_id === run.id)) return;
    importTried.current = run.id;
    reimport.current = null;
    void Promise.resolve().then(() => importRun(run, false)); // 异步调用，effect 里不直接 setState
  }, [run, data.variants, importRun]);

  // 同一个任务又开始干活（继续对话）：上一次的导入结果作废，空闲后重新导入
  const runWorking = Boolean(run && (run.status === 'running' || run.status === 'waiting' || run.status === 'queued' || run.awaiting_reply));
  const workingId = runWorking ? run?.id : undefined;
  useEffect(() => {
    if (!workingId) return;
    importTried.current = null;
    reimport.current = workingId;
    void Promise.resolve().then(() => setImportProblem(current => (current?.runId === workingId ? null : current)));
  }, [workingId]);

  const toggle = (pane: PaneId) => {
    setCollapsed(current => {
      const next = togglePane(current, pane);
      if (!contextual) saveCollapsed(next);
      return next;
    });
  };

  const save = useCallback(async (target: string, row: WorkbenchRow, text: string, expected_text?: string) => {
    await articlesApi.saveText(project.id, { target, section_id: row.section_id, paragraph_id: row.paragraph_id, text, expected_text });
    // 修改记录里有 9 段是改写时把 [文字](链接) 一起删了，用户自己没发觉
    const lost = linkCount(target === project.id ? row.web : row.alt[target]) - linkCount(text);
    if (lost > 0) toast.warning(`这段比原来少了 ${lost} 个链接。不是有意删的话，按 Ctrl+Z 撤销`);
    queryClient.setQueryData<WorkbenchData>(articleKeys.workbench(project.id), current => current && {
      ...current,
      rows: current.rows.map(item => item.key !== row.key ? item : target === project.id
        ? { ...item, web: text }
        : { ...item, alt: { ...item.alt, [target]: text } }),
    });
  }, [project.id, queryClient]);

  const markReading = async (key: string | null) => {
    if (markLock.current) return;
    markLock.current = true;
    setMarkBusy(true);
    try {
      await queryClient.cancelQueries({ queryKey: articleKeys.workbench(project.id) });
      const result = await articlesApi.setReadingMark(project.id, key);
      queryClient.setQueryData<WorkbenchData>(articleKeys.workbench(project.id), current => current && {
        ...current, reading_mark: result.reading_mark,
      });
    } catch (error) {
      toast.error(`阅读标记没保存上：${error instanceof Error ? error.message : '请重试'}`);
    } finally {
      markLock.current = false;
      setMarkBusy(false);
    }
  };

  /** 「已发送」：译文在系统外发出去后手动标；标之前先把正在改的段落存好，指纹才对得上 */
  const setSent = async (sent: boolean) => {
    if (sentBusy) return;
    setSentBusy(true);
    try {
      if (sent && !(await flushEdits())) {
        toast.error('有段落没保存上，先处理再标记');
        return;
      }
      await queryClient.cancelQueries({ queryKey: articleKeys.workbench(project.id) });
      const result = await articlesApi.setSent(project.id, sent);
      queryClient.setQueryData<WorkbenchData>(articleKeys.workbench(project.id), current => current && { ...current, sent: result.sent });
      void queryClient.invalidateQueries({ queryKey: ['articles', 'library'] });
      void queryClient.invalidateQueries({ queryKey: articleKeys.projects });
      toast.success(sent ? '已标记为已发送' : '已撤销「已发送」');
    } catch (error) {
      toast.error(`没保存上：${error instanceof Error ? error.message : '请重试'}`);
    } finally {
      setSentBusy(false);
    }
  };

  /** 取导出的 Markdown；QA 没过时问一句「仍然导出？」，不导就把原来的错误抛出去 */
  const loadExport = async (target: string, format: 'zh' | 'en'): Promise<ExportResult> => {
    try {
      return await articlesApi.exportMarkdown(target, format);
    } catch (error) {
      if (format === 'zh' && isQaBlocked(error)
        && await confirmAction({ title: '质量检查没通过，仍然导出？', description: (error as Error).message, confirmLabel: '仍然导出' })) {
        return articlesApi.exportMarkdown(target, format, true);
      }
      throw error;
    }
  };

  const exportVersion = async (target: string, format: 'zh' | 'en') => {
    try {
      const result = await loadExport(target, format);
      downloadText(result.filename, result.content);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导出失败');
    }
  };

  // 复制成功没有别处能显示：桌面上写在「导出」按钮上两秒半，手机上（按钮收进了「⋯」）用 toast
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const notify = (text: string | null, linger = true) => {
    clearTimeout(noticeTimer.current);
    if (text && isMobile && linger) {
      setExportNotice(null);
      toast.success(text);
      return;
    }
    setExportNotice(text);
    if (text && linger) noticeTimer.current = setTimeout(() => setExportNotice(null), 2500);
  };
  useEffect(() => () => clearTimeout(noticeTimer.current), []);

  const copyPrimary = (how: 'text' | 'wechat') => {
    // 剪贴板要在点击这一下就开始写，内容（导出、排版）随后再到
    const markdown = loadExport(primary.id, 'zh').then(result => result.content);
    if (how === 'wechat') notify('正在排版…', false);
    (how === 'wechat' ? copyForWechat(markdown) : copyFullText(markdown)).then(
      () => {
        notify(how === 'wechat' ? '已复制，可粘到公众号' : '已复制全文');
        // 复制了不等于发了，不自动标；顺手问一句
        if (!data.sent) {
          // 顶栏右侧还要继续切换导出格式。提示放在底部，避免盖住导出菜单。
          toast.info('发出去之后可以标记已发送', {
            id: 'article-sent-reminder-' + primary.id,
            position: 'bottom-center',
            action: { label: '标记已发送', onClick: () => void setSent(true) },
            duration: 8000,
          });
        }
      },
      error => {
        notify(null);
        toast.error(`没复制上：${error instanceof Error ? error.message : '请重试'}`);
      },
    );
  };

  const printPrimary = async () => {
    try {
      const result = await loadExport(primary.id, 'zh');
      await printAsPdf(result.content, title);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '没能导出 PDF');
    }
  };

  const openInWechat = async () => {
    try {
      const result = await loadExport(primary.id, 'zh');
      sendToWechatEditor(result.content);
      navigate('/wechat');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '导出失败');
    }
  };

  /** 手动保存：改动本来就自动保存，这里只是让正在改的那段立刻存下，并确认都存好了 */
  const saveNow = useCallback(async () => {
    setSaving(true);
    try {
      await flushEdits(); // 结果（已保存 / N 段没保存上）由顶栏 SaveStatus 显示
    } finally {
      setSaving(false);
    }
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        void saveNow();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [saveNow]);

  // 不在编辑框里按撤销/重做：改回页面上最近改过的那一段（在编辑框里由编辑框自己处理）
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const shortcut = undoShortcut(event);
      if (!shortcut || event.defaultPrevented || typingOrDialog(event.target)) return;
      if (shortcut === 'undo' ? editHistory.undoLatest() : editHistory.redoLatest()) event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  /** 网页版下拉框默认的模型：这篇上次用的（后端记的），没记过就用浏览器里上次选的；空串 = 后台默认 */
  const [webPick, setWebPick] = useState<string | null>(null);
  const webModel = webPick ?? (project.web_model || loadWebModel());

  /** 正在发「继续翻译」请求的那一版：按钮先收起、状态行写「正在开始」，防止连点重复发请求 */
  const [starting, setStarting] = useState<string | null>(null);
  const startingRef = useRef(false);

  /** 继续翻译：网页版用状态行下拉框里选的模型，模型版固定用它自己的模型 */
  const continueTranslation = async (version: VersionView) => {
    if (startingRef.current) return;
    startingRef.current = true;
    const model = version.source === 'web' ? webModel || undefined : version.fillModel;
    try {
      let sectionIds: string[] | undefined;
      if (!(version.source === 'web' && !rows.some(row => row.web))) {
        const sections = sectionsWithMissing(rows, version.text);
        if (sections.length) {
          const names = sections.map(section => `「${section.title}」`).join('、');
          if (!await confirmAction({
            title: `重译缺译段落所在的 ${sections.length} 章？`,
            description: `${names}\n\n这几章里已有的译文（包括你改过的）会被新译文替换，其他章节不动。`,
            confirmLabel: '重译这几章',
          })) return;
          sectionIds = sections.map(section => section.id);
        }
      }
      setStarting(version.id);
      if (version.source === 'web' && !rows.some(row => row.web)) {
        await articlesApi.startWorkflow(project.id, { model });
      } else if (!sectionIds) {
        // 正文都齐、只缺章节标题：按断点续跑，后台只补标题，不动已有译文
        await articlesApi.startWorkflow(version.id, { model, autoAcceptTerms: true });
        toast.info('正文已齐，后台正在补缺的章节标题');
      } else {
        await articlesApi.startWorkflow(version.id, { model, autoAcceptTerms: true, sectionIds });
      }
      if (version.source === 'web') saveWebModel(webModel);
      await refresh();
    } catch (error) {
      // 已经在翻（别的页面点过、或上一次请求其实成功了）：不算错，刷新出进度
      if (error instanceof ApiErrorWrapper && error.status === 409) {
        toast.info('这一版已经在翻了');
        await refresh();
      } else {
        toast.error(error instanceof Error ? error.message : '没能开始');
      }
    } finally {
      startingRef.current = false;
      setStarting(null);
    }
  };

  /** 状态行：刚点了继续翻译、后台还没报上来进度时，先写「正在开始」，行动收起来 */
  const withStarting = (version: VersionView): VersionView => starting === version.id
    ? { ...version, tone: 'busy', line: ['正在开始…'], actions: [] } : version;

  /** 网页版「继续翻译 / 开始翻译」前面放模型下拉框 */
  const actionExtra = (version: VersionView) => (action: VersionAction) =>
    action.kind === 'continue' && version.source === 'web' ? (
      <ModelSelector value={webModel || undefined} onChange={setWebPick} disabled={busy}
        className="h-6 w-auto max-w-[12rem] gap-1 px-2 text-[12px]" />
    ) : null;

  /** 交给 Agent：有旧任务先停干净再开新的。成功返回 true（弹框据此关掉）。 */
  const startAgent = async (choice: AgentChoice): Promise<boolean> => {
    if (agentStartLock.current) return false;
    agentStartLock.current = true;
    setBusy(true);
    setStartError(null);
    try {
      if (project.claude_run_id) {
        // 防止停下来的半成品被当成结果导入
        importTried.current = project.claude_run_id;
        try {
          const stopped = await skillsApi.stop(project.claude_run_id);
          queryClient.setQueryData(articleKeys.claudeRun(stopped.id), stopped);
        } catch (error) {
          // 那段 Agent 对话已被删掉：没有东西可停，直接开新的
          if (!(error instanceof ApiErrorWrapper && error.status === 404)) throw error;
        }
      }
      const nextRun = await startClaudeTrack(project.id, choice, title);
      saveAgentChoice(choice);
      queryClient.setQueryData(articleKeys.claudeRun(nextRun.id), nextRun);
      queryClient.setQueryData<WorkbenchData>(articleKeys.workbench(project.id), current => current && {
        ...current, project: { ...current.project, claude_run_id: nextRun.id },
      });
      setImportProblem(null);
      importTried.current = null;
      const versionId = `${project.id}--${choice.harness}`;
      if (versionId !== primary.id) setCompareId(versionId);
      await refresh();
      return true;
    } catch (error) {
      // 弹框还开着，错误写在里面
      setStartError(isUnauthorized(error) ? '先去 Agent 页登录一次（只需一次）' : error instanceof Error ? error.message : '没能交出去');
      return false;
    } finally {
      agentStartLock.current = false;
      setBusy(false);
    }
  };

  const makePrimary = async (version: VersionView) => {
    if (!(await flushEdits())) {
      toast.error('有段落没保存上，先处理再换主译本');
      return;
    }
    const previous = primary.id;
    try {
      // 先停掉进行中的刷新，免得旧数据盖掉新选的主译本；服务器没存上就什么都不改
      await queryClient.cancelQueries({ queryKey: articleKeys.workbench(project.id) });
      await articlesApi.setPrimary(project.id, version.id);
      queryClient.setQueryData<WorkbenchData>(articleKeys.workbench(project.id), current => current && {
        ...current, project: { ...current.project, primary_target: version.id, primary: version.id },
      });
      setCompareId(previous);
      // 文章列表里的进度跟着主译本走
      void queryClient.invalidateQueries({ queryKey: ['articles', 'library'] });
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '没能设为主译本');
    }
  };

  const switchCompare = async (id: string) => {
    if (id === compare?.id) return;
    if (!(await flushEdits())) {
      toast.error('有段落没保存上，先处理再切换');
      return;
    }
    setCompareId(id);
  };

  const onAction = (version: VersionView, action: VersionAction) => {
    if (action.kind === 'confirm-terms') setDrawer({ kind: 'terms', projectId: version.id, jobId: action.jobId });
    else if (action.kind === 'open-run' && run) setDrawer({ kind: 'claude', run });
    else if (action.kind === 'continue') void continueTranslation(version);
    else if (action.kind === 'login') navigate('/skills');
    else if (action.kind === 'locate-missing') {
      const row = rows.find(item => item.kind !== 'image' && !version.text(item)?.trim());
      const pane = version.id === primary.id ? 'main' : 'compare';
      if (isMobile) setMobilePane(pane);
      if (row) {
        requestAnimationFrame(() => document.querySelector(`[data-pane-body="${pane}"] [data-rows~="${row.key}"]`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'center' }));
      }
    }
    else if (action.kind === 'force-import' && run) {
      if (forceLock.current) return;
      forceLock.current = true;
      setImportProblem(null); // 状态行变成「正在导入」；失败时 importRun 会把问题写回来
      void importRun(run, true).finally(() => { forceLock.current = false; });
    }
  };

  const menuFor = (version: VersionView): MenuItem[] => [
    ...(version.pending ? [] : [{ label: '看我改了什么', onSelect: () => setChanges({ projectId: project.id, target: version.id, label: version.name, title }) }]),
    ...(version.harness && run && (run.harness ?? 'claude') === version.harness
      ? [{ label: `看 ${version.name} 的对话`, onSelect: () => setDrawer({ kind: 'claude', run }) }] : []),
  ];

  const retranslate = (version: VersionView) => version.translate === 'retranslate' && version.harness ? (
    <RetranslatePopover projectId={project.id} version={version} stopping={stopping} busy={busy}
      error={startError} onOpen={() => setStartError(null)} onConfirm={model => startAgent({ harness: version.harness!, model })}>
      <IconAction label="重新翻译" className="data-[state=open]:bg-ink-wash data-[state=open]:text-text-primary">
        <RefreshCw aria-hidden className="h-4 w-4" strokeWidth={STROKE} />
      </IconAction>
    </RetranslatePopover>
  ) : null;

  const placeholder = (version: VersionView) => version.tone === 'busy' ? '翻译中…' : '还没有译文，可以直接写';
  /** 还没有译文的版本：整栏只说一句，不在每段重复 */
  const pendingNote = (version: VersionView) => version.pending
    ? <p className={cn(MEASURE, 'pt-1 text-[15px] text-text-muted [font-family:var(--font-display)]')}>译文还没出来</p> : undefined;
  /** 同一版整篇换过（重翻导入）时变：PaneGrid 只在这时淡入 */
  const contentKey = (version: VersionView) => version.pending ? 'pending' : version.variant?.import?.imported_at ?? '';

  const columns: Record<PaneId, PaneColumn> = {
    source: {
      id: 'source',
      title: '英文',
      header: { eyebrow: '原文', title: <VersionName english>English</VersionName>,
        line: <PlainLine>{words.toLocaleString('en-US')} 词</PlainLine> },
    },
    main: {
      id: 'main',
      title: '主译本',
      primary: true,
      versionKey: primary.id,
      contentKey: contentKey(primary),
      tone: primary.tone,
      readOnly: primary.readOnly,
      header: { primary: true, eyebrow: '主译本', title: <VersionName>{primary.name}</VersionName>,
        line: <StatusLine version={withStarting(primary)} onAction={action => onAction(primary, action)} actionExtra={actionExtra(primary)} />,
        actions: <>{retranslate(primary)}<ColumnMenu label="主译本的更多操作" items={menuFor(primary)} /></> },
      text: primary.text,
      save: (row, text) => save(primary.id, row, text),
      placeholder: placeholder(primary),
      empty: pendingNote(primary),
      adopt: compare && !compare.pending ? { label: compare.name, text: compare.text } : undefined,
    },
    compare: compare ? {
      id: 'compare',
      title: '对照',
      versionKey: compare.id,
      contentKey: contentKey(compare),
      tone: compare.tone,
      readOnly: compare.readOnly || compare.pending,
      header: { eyebrow: '对照',
        title: <VersionTabs versions={others} value={compare.id} onChange={id => void switchCompare(id)} forceMenu={isMobile} controls="pane-compare"
          add={addable.length ? (
            <AddAgentPopover options={addable} stopping={stopping} busy={busy} error={startError} onOpen={() => setStartError(null)} onConfirm={startAgent}>
              <AddVersionButton />
            </AddAgentPopover>
          ) : null} />,
        line: <StatusLine version={withStarting(compare)} onAction={action => onAction(compare, action)} actionExtra={actionExtra(compare)} />,
        actions: <>
          {retranslate(compare)}
          {!compare.pending && (
            <button type="button" onClick={() => void makePrimary(compare)}
              className={cn('mr-0.5 inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 text-[12.5px] font-medium text-primary-700 transition-colors hover:bg-primary-50', FOCUS_RING)}>
              <Star aria-hidden className="h-3.5 w-3.5" strokeWidth={STROKE} />设为主译本
            </button>
          )}
          <ColumnMenu label="对照的更多操作" items={menuFor(compare)} />
        </> },
      text: compare.text,
      save: (row, text) => save(compare.id, row, text),
      placeholder: placeholder(compare),
      empty: pendingNote(compare),
      adopt: { label: primary.name, text: primary.text },
    } : {
      id: 'compare',
      title: '对照',
      header: { eyebrow: '对照', title: <VersionName>还没有别的版本</VersionName>,
        line: <PlainLine>用 Agent 翻一版，就能左右对照</PlainLine> },
      text: () => null,
      save: async () => undefined,
      readOnly: true,
      empty: <CompareEmpty options={addable} stopping={stopping} busy={busy} error={startError} onStart={startAgent} />,
    },
  };

  // 标记的那一段已经不在了（文章重新导入过）：不显示标记，不拿别的段落顶替
  const markIndex = data.reading_mark ? rows.findIndex(row => row.key === data.reading_mark?.key) : -1;
  const readingProgress = useMemo(() => {
    if (markIndex < 0) return null;
    // 读到百分之几：按原文字数算到标记那一段开头
    const length = (row: WorkbenchRow) => (row.kind === 'image' ? 0 : row.source.length);
    const total = rows.reduce((sum, row) => sum + length(row), 0) || 1;
    const before = rows.slice(0, markIndex).reduce((sum, row) => sum + length(row), 0);
    const row = rows[markIndex];
    return { percent: Math.min(99, Math.round((before / total) * 100)), text: primary.text(row) || row.source };
  }, [rows, markIndex, primary]);
  const primaryActions = [
    { label: '下载 Markdown', icon: Download, onSelect: () => void exportVersion(primary.id, 'zh') },
    { label: '导出 PDF', icon: FileText, onSelect: () => void printPrimary() },
    { label: '复制全文', icon: ClipboardCopy, onSelect: () => copyPrimary('text') },
    { label: '复制为公众号格式', icon: Newspaper, onSelect: () => copyPrimary('wechat') },
    { label: '在微信排版中打开', icon: ExternalLink, onSelect: () => void openInWechat() },
  ];
  const exportItems = [
    { label: '英文原文', onSelect: () => void exportVersion(project.id, 'en') },
    ...versions.filter(version => !version.pending && version.id !== primary.id).map(version => ({
      label: `${version.name}${version.model ? `（${version.model}）` : ''}`,
      onSelect: () => void exportVersion(version.id, 'zh'),
    })),
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-bg-primary">
      {contextual && <SaveOnReturn />}
      {!immersive && (
        <WorkbenchTopBar projectId={project.id} title={title} original={title !== project.title ? project.title : null}
          onShowList={onShowList} imageCount={images.length} onShowImages={() => setGalleryOpen(true)}
          save={<SaveStatus saving={saving} onSave={() => void saveNow()} compact={isMobile} />} compact={isMobile}
          mark={readingProgress} onJump={() => setReadingJump(n => n + 1)} onClearMark={() => void markReading(null)} markBusy={markBusy}
          onExportPrimary={() => void exportVersion(primary.id, 'zh')} primaryActions={primaryActions} exportItems={exportItems}
          exportNotice={exportNotice} sent={data.sent ?? null} onSetSent={sent => void setSent(sent)} sentBusy={sentBusy}
          onImmersive={enterImmersive} legacyHref={`/document/${project.id}`} originalUrl={project.original_url} />
      )}
      {!immersive && <div className="mx-4 mt-1 flex shrink-0 flex-wrap justify-end gap-2">
        {!data.sent && <WechatArticle key={'wx-' + primary.id} project={primary.id}
          unsaved={() => saving || unsavedEdits.any()} />}
        <TermCheck key={primary.id} project={primary.id} sent={!!data.sent}
          rows={rows.map((r, i) => ({
            key: r.key, source: r.source, label: '第 ' + (i + 1) + ' 段',
            markdown: (text: string) => {
              if (r.kind === 'image') return '![](' + r.source + ')';
              if (r.kind === 'section') return '## ' + text;
              if (r.heading_level) return '#'.repeat(r.heading_level) + ' ' + text;
              if (r.kind === 'li') return '- ' + text;
              if (r.kind === 'blockquote') return '> ' + text;
              return text;
            },
            text: primary.text(r) || '', manual: primary.readOnly || !r.paragraph_id ||
              r.kind === 'code' || !!r.manual_targets?.includes(primary.id),
          }))}
          locate={key => {
            setMobilePane('main');
            requestAnimationFrame(() => document.querySelector('[data-pane-body="main"] [data-rows~="' + CSS.escape(key) + '"]')
              ?.scrollIntoView({ block: 'center' }));
          }}
          apply={async changes => {
            if (unsavedEdits.any()) throw new Error('请先保存正在编辑的段落');
            const changed = [];
            try {
              for (const change of changes) {
                const row = rows.find(r => r.key === change.key);
                if (!row) throw new Error('段落已变更');
                await save(primary.id, row, change.after, change.before);
                changed.push(change);
              }
            } catch (error) {
              for (const c of changed.reverse()) {
                const row = rows.find(r => r.key === c.key);
                if (row) await save(primary.id, row, c.before, c.after);
              }
              throw error;
            } finally { void queryClient.invalidateQueries({ queryKey: articleKeys.workbench(project.id) }); }
          }} />
      </div>}
      {/* 从 Slack thread 里点「翻译长文 / Claude 精翻」导入的：一点回到原 thread */}
      {!immersive && <SlackSourceLink projectId={project.id} className="mx-4 mt-2 w-auto max-w-sm shrink-0 self-start" />}

      {isMobile && (
        <div className="mx-4 my-2.5 grid shrink-0 grid-cols-3 gap-0.5 rounded-full bg-bg-inset p-[3px] text-[13px]" role="tablist" aria-label="切换栏">
          {PANES.map(id => (
            <button key={id} type="button" role="tab" data-tab-id={id} aria-selected={mobilePane === id} aria-controls={`pane-${id}`}
              tabIndex={mobilePane === id ? 0 : -1} onClick={() => setMobilePane(id)}
              onKeyDown={event => onTabKeys(event, PANES, mobilePane, id => setMobilePane(id as PaneId))}
              className={cn('h-8 rounded-full', FOCUS_RING, mobilePane === id ? 'bg-bg-secondary font-medium text-text-primary shadow-thumb' : 'text-text-muted')}>
              {columns[id].title}
            </button>
          ))}
        </div>
      )}

      <PaneGrid rows={rows} columns={columns} collapsed={collapsed} onToggle={toggle} mobilePane={isMobile ? mobilePane : null}
        readingMark={data.reading_mark} markBusy={markBusy} onMark={key => void markReading(key)} jump={readingJump}
        cover={images[0]?.key === COVER_KEY ? images[0].src : null} onOpenImage={openImage} focusImage={focusImage}
        corner={immersive ? (
          <IconAction label="退出沉浸模式" title="退出沉浸模式（Esc）" onClick={exitImmersive}>
            <Minimize2 aria-hidden className="h-4 w-4" strokeWidth={STROKE} />
          </IconAction>
        ) : null} />

      <TrackDrawer state={drawer} mainId={project.id} onClose={() => { setDrawer(null); void refresh(); void claudeRun.refetch(); }} />
      <ChangesDrawer state={changes} onClose={() => setChanges(null)} />
      <ImageGallery images={images} open={galleryOpen} onClose={() => setGalleryOpen(false)} onLocate={locateImage}
        onZoom={index => { setGalleryOpen(false); setViewing(index); }} />
      <ImageViewer images={images} index={viewing} onIndex={setViewing} onClose={() => setViewing(null)} onLocate={locateImage} />
    </div>
  );
}
