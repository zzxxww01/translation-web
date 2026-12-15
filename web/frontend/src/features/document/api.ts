import { apiClient } from '../../shared/api/client';
import type { TranslationStatus } from '../confirmation/types';
import type {
  Project,
  TranslationCompleteness,
  Section,
  CreateProjectDto,
  AnalysisResult,
  SectionAnalysis,
} from '../../shared/types';
import { ParagraphStatus, REQUEST_TIMEOUTS } from '../../shared/constants';

export interface WordMeaningMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface UpdateParagraphPayload {
  translation?: string;
  status?: ParagraphStatus;
  edit_source?: string;
  source_text?: string;
}

export interface ConsistencyIssue {
  section_id: string;
  paragraph_index: number;
  issue_type: string;
  description: string;
  auto_fixable: boolean;
  fix_suggestion?: string | null;
}

export interface LatestConsistencyReportResponse {
  project_id: string;
  report: {
    is_consistent: boolean;
    issue_count: number;
    total_issues: number;
    auto_fixable_count: number;
    manual_review_count: number;
    issues: ConsistencyIssue[];
  } | null;
  run_id?: string;
  status?: string;
  started_at?: string;
  finished_at?: string;
  artifacts_path?: string;
  source?: string;
  message?: string;
}

export interface ReviewGapSection {
  section_id: string;
  title: string;
  paragraphs: number;
}

export interface ReviewGaps {
  unreviewed_sections: ReviewGapSection[];
  manual_review_sections: ReviewGapSection[];
}

/** 本次运行覆盖已有译文的范围。resume=只补未译段落（默认）。 */
export type RetranslateOption =
  | { scope: 'resume' }
  | { scope: 'all' }
  | { scope: 'section'; sectionIds: string[] };

export interface LegacyEfficiencyOptions {
  stage_resume?: boolean;
  resume_stages?: boolean;
  prescan_concurrency?: number;
  compact_review?: boolean;
  model_scope?: 'all' | 'draft';
  profile?: 'default' | 'fast' | 'premium';
  max_stage_seconds?: number;
  stage_timeout_seconds?: number;
  max_stage_calls?: number;
  max_run_seconds?: number;
  run_timeout_seconds?: number;
  max_run_calls?: number;
  max_run_estimated_tokens?: number;
  max_request_input_tokens?: number;
  reserved_output_tokens?: number;
  max_context_tokens?: number;
}

export interface LongformCostOptions {
  model_scope?: 'all' | 'draft';
  model_profile?: 'default' | 'fast' | 'premium';
  efficiency?: LegacyEfficiencyOptions;
}

function normalizeCostOptions(options?: LongformCostOptions | LegacyEfficiencyOptions): LongformCostOptions {
  if (!options) return {};
  // Scope by itself belongs to the new public API. Any legacy-only field means
  // the complete object is the old nested efficiency policy, not stray root keys.
  const legacyKeys = Object.keys(options).filter(key => !['model_scope', 'model_profile', 'efficiency'].includes(key));
  if (legacyKeys.length) {
    if ('efficiency' in options || 'model_profile' in options) {
      throw new Error('Do not mix flat and nested efficiency options');
    }
    return { efficiency: { ...options } as LegacyEfficiencyOptions };
  }
  return { ...options } as LongformCostOptions;
}

export interface LongformWorkflowStartResponse {
  status: 'started';
  project_id: string;
  run_id: string;
  term_review_job_id: string | null;
  term_review_timeout_seconds: number;
  method: 'normal' | 'four-step';
  model?: string | null;
  retranslate_scope?: 'resume' | 'section' | 'all';
  retranslate_section_ids?: string[];
  resumed: boolean;
  resume_checkpoint?: {
    translated_paragraphs: number;
    total_paragraphs: number;
    translated_sections: number;
    total_sections: number;
    remaining_paragraphs: number;
    source_run_id?: string | null;
    source_run_status?: string | null;
  } | null;
}

/**
 * 长文翻译 API
 */
export const documentApi = {
  /**
   * 获取所有项目
   */
  getProjects: () => apiClient.get<Project[]>('/projects'),

  /**
   * 获取项目详情
   */
  getProject: (id: string) => apiClient.get<Project>(`/projects/${id}`),

  /**
   * 创建新项目
   */
  createProject: (data: CreateProjectDto) =>
    apiClient.post<Project>('/projects', data),

  /**
   * 上传文件创建项目
   */
  uploadProject: (formData: FormData) =>
    apiClient.postForm<Project>('/projects/upload', formData),

  /**
   * 获取章节详情
   */
  getSection: (projectId: string, sectionId: string) =>
    apiClient.get<Section>(`/projects/${projectId}/sections/${sectionId}`),

  /**
   * 翻译段落
   */
  translateParagraph: (
    projectId: string,
    sectionId: string,
    paragraphId: string,
    instruction?: string,
    optionId?: string,
  ) =>
    apiClient.post<{ id: string; translation: string; status: ParagraphStatus; confirmed?: string | null }>(
      `/projects/${projectId}/sections/${sectionId}/paragraphs/${paragraphId}/translate`,
      { instruction, option_id: optionId },
      {
        timeout: REQUEST_TIMEOUTS.PARAGRAPH_TRANSLATE,
        retry: false,
      }
    ),

  /**
   * 查询选中词语含义（支持连续追问）
   */
  queryWordMeaning: (
    projectId: string,
    sectionId: string,
    paragraphId: string,
    word: string,
    query: string,
    history: WordMeaningMessage[] = [],
  ) =>
    apiClient.post<{ answer: string }>(
      `/projects/${projectId}/sections/${sectionId}/paragraphs/${paragraphId}/word-meaning`,
      { word, query, history },
      {
        timeout: REQUEST_TIMEOUTS.PARAGRAPH_WORD_MEANING,
        retry: false,
      }
    ),

  /**
   * 确认段落翻译
   */
  confirmParagraph: (
    projectId: string,
    sectionId: string,
    paragraphId: string,
    translation: string
  ) =>
    apiClient.put(
      `/projects/${projectId}/sections/${sectionId}/paragraphs/${paragraphId}/confirm`,
      { translation }
    ),

  updateParagraph: (
    projectId: string,
    sectionId: string,
    paragraphId: string,
    data: UpdateParagraphPayload
  ) =>
    apiClient.put<{ id: string; translation?: string; status: ParagraphStatus; confirmed?: string | null }>(
      `/projects/${projectId}/sections/${sectionId}/paragraphs/${paragraphId}`,
      data
    ),

  /**
   * 分析项目
   */
  analyzeProject: (projectId: string) =>
    apiClient.post<AnalysisResult>(`/projects/${projectId}/analyze`),

  /**
   * 分析章节
   */
  analyzeSection: (projectId: string, sectionId: string) =>
    apiClient.post<SectionAnalysis>(
      `/projects/${projectId}/sections/${sectionId}/analyze`
    ),

  /**
   * 批量翻译章节
   */
  batchTranslate: (projectId: string, sectionId: string) =>
    apiClient.post<{ translated_count: number }>(
      `/projects/${projectId}/sections/${sectionId}/translate_all`
    ),

  /**
   * 导出项目
   */
  exportProject: (projectId: string, format: 'en' | 'zh' = 'zh', allowQaOverride = false) =>
    apiClient.post<{
      content: string; path: string; filename: string; format: string;
      translation_completeness?: TranslationCompleteness | null;
      is_incomplete?: boolean;
      qa_override_requested?: boolean;
    }>(
      `/projects/${projectId}/export`,
      undefined,
      { params: { format, allow_qa_override: allowQaOverride } }
    ),

  getLatestConsistencyReport: (projectId: string) =>
    apiClient.get<LatestConsistencyReportResponse>(
      `/projects/${projectId}/consistency-report`
    ),

  runConsistencyReview: (projectId: string) =>
    apiClient.post<{
      is_consistent: boolean;
      style_score: number;
  style_checked?: boolean;
  terminology_checked?: boolean;
  reviewed_paragraphs?: number;
  total_paragraphs?: number;
      issue_count: number;
      auto_fixable_count: number;
      manual_review_count: number;
      issues: ConsistencyIssue[];
    }>(`/projects/${projectId}/consistency-review`),

  /** 只有初译、没审校完的章节（审校出错 / 超时退回初译的）；审校跑完但仍有问题的另列 */
  getReviewGaps: (projectId: string) =>
    apiClient.get<ReviewGaps>(`/projects/${projectId}/review-gaps`),

  getTranslationStatus: (projectId: string) =>
    apiClient.get<TranslationStatus>(`/projects/${projectId}/translation-status`),

  startLongformWorkflow: (
    projectId: string,
    method: 'normal' | 'four-step',
    model?: string,
    retranslate?: RetranslateOption,
    costOptions?: LongformCostOptions | LegacyEfficiencyOptions,
  ) =>
    apiClient.post<LongformWorkflowStartResponse>(
      `/projects/${projectId}/translation-workflow`,
      {
        method,
        model,
        ...normalizeCostOptions(costOptions),
        retranslate_scope: retranslate?.scope ?? 'resume',
        // 后端在 scope != 'section' 时带 id 会直接报错，这里保持严格对齐
        retranslate_section_ids:
          retranslate?.scope === 'section' ? retranslate.sectionIds : [],
      },
      { retry: false },
    ),

  stopLongformTranslation: (projectId: string) =>
    apiClient.post<{ status: string; project_id: string; run_id?: string }>(
      `/projects/${projectId}/translation-cancel`
    ),

  /**
   * 批量翻译指定段落
   */
  batchTranslateParagraphs: (
    projectId: string,
    sectionId: string,
    paragraphIds: string[],
    instruction?: string,
    optionId?: string,
  ) =>
    apiClient.post<{
      translations: Array<{
        id: string;
        translation: string;
        status: ParagraphStatus;
        confirmed?: string | null;
      }>;
      success_count: number;
      error_count: number;
      errors: Array<{ id: string; error: string }>;
    }>(
      `/projects/${projectId}/sections/${sectionId}/translate_batch`,
      {
        paragraph_ids: paragraphIds,
        instruction,
        option_id: optionId,
      },
      {
        timeout: REQUEST_TIMEOUTS.PARAGRAPH_BATCH_TRANSLATE,
        retry: false,
      }
    ),

  /**
   * 全文一键翻译 (SSE 流式)
   * 返回 EventSource 的 URL
   */
  getFullTranslateUrl: (projectId: string) =>
    `/api/projects/${projectId}/translate-stream`,

  /**
   * 删除项目
   */
  deleteProject: (projectId: string) =>
    apiClient.delete<{ message: string }>(`/projects/${projectId}`),
};
