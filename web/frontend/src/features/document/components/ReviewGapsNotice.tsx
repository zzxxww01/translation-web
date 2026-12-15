import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';
import { Button } from '@/components/ui/button-extended';
import { documentApi } from '../api';

/**
 * 「N 章只有初译」：四步法的审校（反思 / 定点修订）出错或超时时，章节会退回初译继续往下走。
 * 点「重审」= 继续翻译：复用已有初译，只重跑这些章节的审校（审校后仍有问题的章节也会顺带再审一次）。
 */
export function ReviewGapsNotice({ projectId, busy, onReview, onSectionSelect }: {
  projectId: string;
  busy: boolean;
  onReview: () => void;
  onSectionSelect: (sectionId: string) => void;
}) {
  const gaps = useQuery({
    queryKey: ['review-gaps', projectId],
    queryFn: () => documentApi.getReviewGaps(projectId),
    enabled: !busy,
    staleTime: 30_000,
  });
  // 一轮翻译结束后重新看一次
  const { refetch } = gaps;
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) void refetch();
    wasBusy.current = busy;
  }, [busy, refetch]);

  const sections = gaps.data?.unreviewed_sections ?? [];
  if (busy || !sections.length) return null;
  const paragraphs = sections.reduce((sum, s) => sum + s.paragraphs, 0);
  return (
    <div role="status" className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
      <p className="font-medium">有 {sections.length} 章只有初译，没审校完（{paragraphs} 段）</p>
      <p className="mt-1 text-amber-800">审校时模型出错或超时，这几章退回了初译：</p>
      <ul className="mt-1.5 space-y-0.5">
        {sections.map(s => (
          <li key={s.section_id}>
            <button type="button" onClick={() => onSectionSelect(s.section_id)} className="truncate text-left hover:underline" title={s.title}>
              · {s.title}
            </button>
          </li>
        ))}
      </ul>
      <Button variant="outline" size="sm" className="mt-2 w-full bg-white" leftIcon={<RotateCcw className="h-3.5 w-3.5" />} onClick={onReview}>
        重审这 {sections.length} 章（保留初译，只补审校）
      </Button>
    </div>
  );
}
