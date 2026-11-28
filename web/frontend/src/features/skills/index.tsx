import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ArrowLeft, LayoutList, LogOut, Settings } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import { agentKey, findAgent, GENERAL_KEY, normalizeCatalog } from './agents';
import { skillsApi } from './api';
import { isUnauthorized, skillKeys, useCatalog, useRuns, useSkillsAuth } from './hooks';
import { AgentDetail, AgentList } from './components/AgentDirectory';
import { LoginPanel } from './components/LoginPanel';
import { NewRunForm } from './components/NewRunForm';
import { RunList } from './components/RunList';
import { RunPanel } from './components/RunPanel';
import { RuntimeUpdatesPanel } from './components/RuntimeUpdatesPanel';

function Spinner() {
  return (
    <div className="flex h-full items-center justify-center">
      <div className="h-7 w-7 animate-spin rounded-full border-4 border-primary border-t-transparent" />
    </div>
  );
}

export function SkillsFeature() {
  const auth = useSkillsAuth();
  if (auth.isPending) return <Spinner />;
  if (auth.error) {
    if (isUnauthorized(auth.error)) return <LoginPanel />;
    return (
      <div className="flex h-full items-center justify-center px-6 text-center text-sm text-text-muted">
        Agent 服务连不上：{auth.error.message}
      </div>
    );
  }
  return <SkillsWorkspace maxUploadMb={auth.data.max_upload_mb} />;
}

function SkillsWorkspace({ maxUploadMb }: { maxUploadMb: number }) {
  const queryClient = useQueryClient();
  const [updatesOpen, setUpdatesOpen] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedId = searchParams.get('run');
  // 删除是异步的，完成时要看「现在」选中的是谁
  const selectedIdRef = useRef(selectedId);
  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);
  // 宽屏上没选对话就显示「新对话」；窄屏列表和内容二选一，所以新对话要单独的 URL 状态
  const creating = !selectedId && searchParams.get('new') === '1';
  // Agent 列表（?agents=1）和某个 Agent 的详情（?agent=<skill 名>，通用 Agent 是 general）
  const browsing = !selectedId && !creating && searchParams.get('agents') === '1';
  const agentParam = searchParams.get('agent');
  const viewingAgent = !selectedId && !creating && agentParam !== null;
  const showDetail = Boolean(selectedId) || creating || browsing || viewingAgent;
  const runs = useRuns(true);
  const catalogQuery = useCatalog(true);
  const catalog = normalizeCatalog(catalogQuery.data);
  const selected = runs.data?.find(run => run.id === selectedId) ?? null;

  const select = (id: string) => setSearchParams({ run: id });
  const openNew = () => setSearchParams({ new: '1' });
  const openAgents = () => setSearchParams({ agents: '1' });
  const fromKey = (key: string | null) => (key === GENERAL_KEY ? '' : key ?? '');
  const shownAgent = viewingAgent ? catalog.find(agent => agent.name === fromKey(agentParam)) ?? null : null;
  const backToList = () => setSearchParams({});
  const removeRun = async (id: string) => {
    await skillsApi.remove(id);
    await queryClient.invalidateQueries({ queryKey: skillKeys.runs });
    if (id === selectedIdRef.current) backToList();
  };
  const pinRun = async (id: string, pinned: boolean) => {
    try {
      await skillsApi.pin(id, pinned);
      await queryClient.invalidateQueries({ queryKey: skillKeys.runs });
    } catch (error) {
      toast.error(`${pinned ? '置顶' : '取消置顶'}没成功：${error instanceof Error ? error.message : error}`);
    }
  };

  const logout = async () => {
    await skillsApi.logout();
    queryClient.removeQueries({ queryKey: ['skills'] });
    await queryClient.refetchQueries({ queryKey: skillKeys.me });
  };

  // cookie 过期后列表接口先报 401：让登录态重新检查，页面切回口令框
  const sessionExpired = isUnauthorized(runs.error);
  useEffect(() => {
    if (sessionExpired) queryClient.invalidateQueries({ queryKey: skillKeys.me });
  }, [sessionExpired, queryClient]);

  return (
    <div className="flex h-full min-h-0">
      {/* 窄屏上列表和内容二选一 */}
      <div
        className={cn(
          'w-full shrink-0 flex-col border-r border-border-subtle bg-[#fbf8f6] md:flex md:w-72',
          showDetail ? 'hidden' : 'flex'
        )}
      >
        <RunList runs={(runs.data ?? []).filter(run => !run.source?.startsWith('slack:'))} catalog={catalog} selectedId={selectedId} onSelect={select} onNew={openNew} onDelete={removeRun} onPin={pinRun} />
        <div className="flex flex-wrap border-t border-border-subtle px-4 py-2">
          <Button variant={browsing || viewingAgent ? 'secondary' : 'ghost'} size="sm" onClick={openAgents}>
            <LayoutList /> 全部 Agent
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setUpdatesOpen(true)}>
            <Settings /> 工具与更新
          </Button>
        </div>
      </div>
      <div className={cn('min-w-0 flex-1 flex-col overflow-hidden', showDetail ? 'flex' : 'hidden md:flex')}>
        {showDetail && (
          <div className="border-b border-border-subtle px-3 py-2 md:hidden">
            <Button variant="ghost" size="sm" onClick={backToList}>
              <ArrowLeft /> 对话记录
            </Button>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-auto">
          {selectedId ? (
            selected ? (
              <RunPanel
                key={selected.id}
                run={selected}
                agent={findAgent(catalog, selected.skill)}
                maxUploadMb={maxUploadMb}
                onDeleted={backToList}
              />
            ) : runs.isPending ? (
              <Spinner />
            ) : (
              <div className="p-8 text-sm text-text-muted">这个对话不存在或已被删除。</div>
            )
          ) : browsing ? (
            <AgentList catalog={catalog} onOpen={agent => setSearchParams({ agent: agentKey(agent) })} />
          ) : viewingAgent ? (
            shownAgent ? (
              <AgentDetail
                agent={shownAgent}
                onBack={openAgents}
                onStart={agent => setSearchParams({ new: '1', agent: agentKey(agent) })}
              />
            ) : catalogQuery.isPending ? (
              <Spinner />
            ) : (
              <div className="p-8 text-sm text-text-muted">没有这个 Agent。</div>
            )
          ) : (
            <NewRunForm
              key={agentParam ?? ''}
              catalog={catalog}
              maxUploadMb={maxUploadMb}
              initialAgent={fromKey(searchParams.get('agent'))}
              onStarted={run => select(run.id)}
              onBrowse={openAgents}
            />
          )}
        </div>
      </div>
      <Dialog open={updatesOpen} onOpenChange={setUpdatesOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>工具与更新</DialogTitle>
            <DialogDescription>查看和更新 Agent 使用的服务器程序。</DialogDescription>
          </DialogHeader>
          {updatesOpen && <RuntimeUpdatesPanel />}
          {/* 登录是全站共用的，退出很少用：2026-11-29 从底栏挪到这里最下面，免得被当成 Agent 的功能 */}
          <div className="mt-2 border-t border-border-subtle pt-3 text-xs text-text-muted">
            <button
              type="button"
              onClick={() => {
                setUpdatesOpen(false);
                void logout();
              }}
              className="inline-flex items-center gap-1 hover:text-text-primary hover:underline"
            >
              <LogOut className="h-3 w-3" /> 退出这台设备的登录
            </button>
            <span> · 整个网站都要重新输口令</span>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
