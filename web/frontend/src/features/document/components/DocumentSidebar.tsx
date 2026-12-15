import type { LongformCostOptions } from "../api";
/**
 * Document sidebar with project picker, section list, translation controls, and export actions.
 */

import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, BookOpen, ChevronDown, Layers, Zap } from 'lucide-react';
import { Button } from '@/components/ui/button-extended';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Progress } from '@/components/ui/progress';
import {
  DEFAULT_TRANSLATION_METHOD,
  TRANSLATION_METHOD_OPTIONS,
  TranslationMethod,
} from '@/shared/constants';
import type { Project, Section } from '@/shared/types';
import { ProjectExport } from './ProjectExport';
import { ProjectSelector } from './ProjectSelector';
import { ReviewGapsNotice } from './ReviewGapsNotice';
import { SectionList } from './SectionList';
import { SlackSourceLink } from './SlackSourceLink';
import { ModelSelector } from '@/components/ModelSelector';
import { cn } from '@/shared/utils';

/** 把秒数格式化为 mm:ss，用于术语预检的已用时展示 */
function formatElapsed(seconds: number): string {
  const minutes = String(Math.floor(seconds / 60)).padStart(2, '0');
  const rest = String(seconds % 60).padStart(2, '0');
  return `${minutes}:${rest}`;
}

interface DocumentSidebarProps {
  sections: Section[];
  activeSectionId: string | null;
  onSectionSelect: (sectionId: string) => void;
  selectedProjectId?: string | null;
  onProjectSelect: (project: Project) => void;
  onProjectDeleted?: () => void;
  onNewProject: () => void;
  onFullTranslate?: (method?: TranslationMethod, model?: string, costOptions?: LongformCostOptions) => void;
  onStopTranslate?: () => void;
  /** 术语预检进行中的取消回调；未传入时不渲染「取消预检」按钮 */
  onCancelTermReview?: () => void;
  isFullTranslating?: boolean;
  isCancelling?: boolean;
  isPreparingFullTranslate?: boolean;
  fullTranslateProgress?: { current: number; total: number } | null;
  currentStep?: string | null;
  activeTranslationProjectId?: string | null;
  projectId?: string;
  className?: string;
  onNavigate?: () => void;
}

export function DocumentSidebar({
  sections,
  activeSectionId,
  onSectionSelect,
  selectedProjectId,
  onProjectSelect,
  onProjectDeleted,
  onNewProject,
  onFullTranslate,
  onStopTranslate,
  onCancelTermReview,
  isFullTranslating,
  isCancelling,
  isPreparingFullTranslate,
  fullTranslateProgress,
  currentStep,
  activeTranslationProjectId,
  projectId,
  className,
  onNavigate,
}: DocumentSidebarProps) {
  const [selectedMethod, setSelectedMethod] = useState<TranslationMethod>(
    DEFAULT_TRANSLATION_METHOD
  );
  const [selectedModel, setSelectedModel] = useState<string | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [modelScope, setModelScope] = useState<'all' | 'draft'>('all');
  const [compactReview, setCompactReview] = useState(false);
  const [prepareElapsedSec, setPrepareElapsedSec] = useState(0);
  const navigate = useNavigate();

  // 术语预检最长可挂 30 分钟（TIMEOUTS.TERM_REVIEW_PREPARE），
  // 这里做一个本地计时，让用户至少能看到已用时而不是一个静止的禁用按钮。
  useEffect(() => {
    if (!isPreparingFullTranslate) {
      return;
    }
    const startedAt = Date.now();
    const timerId = window.setInterval(() => {
      setPrepareElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
    }, 1000);
    return () => {
      window.clearInterval(timerId);
      // 归零，避免下一次预检开始的第一秒沿用上一次的计时
      setPrepareElapsedSec(0);
    };
  }, [isPreparingFullTranslate]);

  const totalParagraphs = sections.reduce((acc, section) => acc + section.total_paragraphs, 0);
  const approvedParagraphs = sections.reduce((acc, section) => acc + section.approved_count, 0);
  const progressPercent = totalParagraphs > 0 ? (approvedParagraphs / totalParagraphs) * 100 : 0;

  const translateProgressPercent =
    fullTranslateProgress && fullTranslateProgress.total > 0
      ? (fullTranslateProgress.current / fullTranslateProgress.total) * 100
      : 0;

  const isTranslateBusy = Boolean(isFullTranslating || isPreparingFullTranslate || isCancelling);
  const isOtherProjectTranslating =
    Boolean(activeTranslationProjectId && projectId && activeTranslationProjectId !== projectId);

  return (
    <aside
      className={cn(
        'flex h-full min-h-0 w-72 shrink-0 flex-col border-r border-border-subtle bg-bg-secondary',
        className
      )}
      aria-label="文档项目与章节导航"
    >
      <div className="border-b border-border-subtle p-3">
        <ProjectSelector
          selectedProjectId={selectedProjectId}
          onProjectSelect={onProjectSelect}
          onProjectDeleted={onProjectDeleted}
          onNewProject={() => {
            onNavigate?.();
            onNewProject();
          }}
          onProjectChange={onNavigate}
        />
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {sections.length > 0 ? (
          <>
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-text-muted">
              章节列表
            </h3>
            <SectionList
              sections={sections}
              activeSectionId={activeSectionId || undefined}
              onSelectSection={(sectionId) => {
                onSectionSelect(sectionId);
                onNavigate?.();
              }}
            />
          </>
        ) : (
          <div className="flex flex-col items-center py-8 text-center text-text-muted">
            <BookOpen className="mb-2 h-10 w-10 opacity-50" />
            <p className="text-sm">选择项目查看章节</p>
          </div>
        )}
      </div>

      {totalParagraphs > 0 && (
        <div className="max-h-[62svh] shrink-0 space-y-3 overflow-y-auto overscroll-contain border-t border-border-subtle p-3">
          <div>
            <div className="mb-2 flex justify-between text-sm">
              <span className="font-medium text-text-secondary">翻译进度</span>
              <span className="font-medium">
                {approvedParagraphs}/{totalParagraphs}
              </span>
            </div>
            <Progress
              value={progressPercent}
              className="h-2"
              aria-label={`翻译审核进度 ${progressPercent.toFixed(0)}%`}
            />
            <p className="mt-1 text-right text-sm text-text-muted">{progressPercent.toFixed(0)}%</p>
          </div>

          {(isFullTranslating || isCancelling) && fullTranslateProgress && (
            <div className="rounded-md bg-primary-500/10 p-3">
              <div className="mb-2 flex items-start justify-between gap-3 text-sm">
                <div className="min-w-0">
                  <span className="font-medium text-primary-500">
                    {isCancelling ? '正在取消...' : currentStep || '正在翻译...'}
                  </span>
                  {currentStep && (
                    <p className="mt-1 truncate text-xs text-primary-400">
                      {translateProgressPercent.toFixed(0)}%
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-primary-500">
                    {fullTranslateProgress.current}/{fullTranslateProgress.total}
                  </span>
                  {onStopTranslate && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={onStopTranslate}
                      disabled={isCancelling}
                    >
                      {isCancelling ? '取消中...' : '取消'}
                    </Button>
                  )}
                </div>
              </div>
              <Progress
                value={translateProgressPercent}
                className="h-1.5"
                aria-label={`全文翻译进度 ${translateProgressPercent.toFixed(0)}%`}
              />
            </div>
          )}

          {isPreparingFullTranslate && (
            <div className="rounded-md bg-primary-500/10 p-3">
              <div className="flex items-start justify-between gap-3 text-sm">
                <div className="min-w-0">
                  <span className="font-medium text-primary-500">术语预检中...</span>
                  {/* 用 text-text-secondary 而非 text-primary-400：后者在
                      bg-primary-500/10 浅底上只有约 2.6:1，达不到 AA。 */}
                  <p className="mt-1 text-xs text-text-secondary">
                    已用时 {formatElapsed(prepareElapsedSec)}
                  </p>
                </div>
                {onCancelTermReview && (
                  <Button variant="outline" size="sm" onClick={onCancelTermReview}>
                    取消预检
                  </Button>
                )}
              </div>
              {onCancelTermReview && (
                <p className="mt-2 text-xs text-text-muted">
                  取消只会中断本地请求，后端预检槽位可能仍被占用，稍后重试即可。
                </p>
              )}
            </div>
          )}

          {isOtherProjectTranslating && (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
              另一个项目正在翻译中：
              <span className="mx-1 font-medium">{activeTranslationProjectId}</span>
              当前项目仍可独立启动翻译。
            </div>
          )}

          {projectId && <SlackSourceLink projectId={projectId} />}

          {onFullTranslate && projectId && (
            <ReviewGapsNotice
              projectId={projectId}
              busy={isTranslateBusy}
              onSectionSelect={onSectionSelect}
              // 不指定模型：沿用这篇开始翻译时的模型（meta web_model）
              onReview={() => onFullTranslate(TranslationMethod.FOUR_STEP, undefined, {
                model_scope: 'all',
                efficiency: { compact_review: false },
              })}
            />
          )}

          {onFullTranslate && projectId && (
            <div className="space-y-2">
              {isFullTranslating ? (
                <Button
                  variant="outline"
                  size="default"
                  onClick={onStopTranslate}
                  leftIcon={<Zap className="h-5 w-5" />}
                  className="w-full"
                >
                  停止全文翻译
                </Button>
              ) : (
                <Button
                  variant="default"
                  size="default"
                  onClick={() => onFullTranslate(selectedMethod, selectedModel || undefined, {
                    model_scope: selectedMethod === 'four-step' ? modelScope : 'all',
                    efficiency: { compact_review: selectedMethod === 'four-step' && compactReview },
                  })}
                  disabled={isTranslateBusy}
                  leftIcon={<Zap className="h-5 w-5" />}
                  className="w-full"
                >
                  {isCancelling ? '等待释放中...' : isPreparingFullTranslate ? '术语预检中...' : '全文一键翻译'}
                </Button>
              )}

              <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen}>
                <CollapsibleTrigger asChild>
                  <button type="button" className="flex w-full items-center gap-1 rounded px-2 py-1 text-xs text-text-muted hover:bg-bg-tertiary">
                    <ChevronDown className={`h-3 w-3 transition-transform ${advancedOpen ? 'rotate-180' : ''}`} />
                    高级选项
                  </button>
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <div className="space-y-3 mt-2 px-1">
                    <div>
                      <label className="text-xs text-text-muted mb-1.5 block">翻译方法</label>
                      <div className="flex items-center gap-1.5">
                        <Layers className="h-3.5 w-3.5 flex-shrink-0 text-text-muted" />
                        <Select
                          value={selectedMethod}
                          onValueChange={(value) => setSelectedMethod(value as TranslationMethod)}
                          disabled={isTranslateBusy}
                        >
                          <SelectTrigger className="h-8 flex-1 text-xs">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {TRANSLATION_METHOD_OPTIONS.map(method => (
                              <SelectItem key={method.id} value={method.id}>
                                {method.name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    </div>
                    <div>
                      <label className="text-xs text-text-muted mb-1.5 block">选择模型</label>
                      <ModelSelector
                        value={selectedModel || undefined}
                        onChange={(model) => setSelectedModel(model || null)}
                        className="h-8 text-xs"
                        disabled={isTranslateBusy}
                      />
                    </div>
                    <div>
                      <label htmlFor="model-scope" className="text-xs text-text-muted mb-1.5 block">所选模型的适用范围</label>
                      <select id="model-scope" value={modelScope} disabled={isTranslateBusy || selectedMethod !== 'four-step'}
                        onChange={(event) => setModelScope(event.target.value as 'all' | 'draft')}
                        className="w-full rounded border bg-background p-1.5 text-xs">
                        <option value="all">所有阶段使用所选模型</option>
                        <option value="draft">仅正文初译，其余按阶段配置</option>
                      </select>
                    </div>
                    <label className="flex items-start gap-2 text-xs text-text-muted">
                      <input type="checkbox" checked={compactReview} disabled={isTranslateBusy || selectedMethod !== 'four-step'}
                        onChange={(event) => setCompactReview(event.target.checked)} />
                      <span>精简审校说明：检查照常做，只是少写重复的说明和评分。</span>
                    </label>
                  </div>
                </CollapsibleContent>
              </Collapsible>
            </div>
          )}

          {projectId && (
            <Button
              variant="outline"
              size="default"
              leftIcon={<BarChart3 className="h-4 w-4" />}
              className="w-full"
              onClick={() => {
                // 必须走 react-router：整页跳转会销毁 fullTranslationService 单例与 SSE 流，
                // 进行中的全文翻译会中断，内存里的草稿也会丢失。
                onNavigate?.();
                navigate(`/document/${projectId}/quality-report`);
              }}
            >
              查看质量报告
            </Button>
          )}

          {projectId && <ProjectExport key={projectId} projectId={projectId} />}
        </div>
      )}
    </aside>
  );
}
