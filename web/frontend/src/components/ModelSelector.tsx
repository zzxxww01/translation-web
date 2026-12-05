import React, { useEffect, useState } from 'react';
import { Cpu } from 'lucide-react';
import { modelsApi } from '../shared/api/models';
import type { ProviderInfo } from '../shared/types';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

interface ModelSelectorProps {
  value?: string;
  onChange: (model: string) => void;
  className?: string;
  disabled?: boolean;
  /**
   * 记住的模型已不在可选列表里（被隐藏或下线）时自动改回默认模型。只给「记住上次选择」的页面开：
   * 文章工作台会传项目当时用的隐藏别名，不能被改掉。
   */
  resetHidden?: boolean;
}

export const ModelSelector: React.FC<ModelSelectorProps> = ({
  value,
  onChange,
  className = '',
  disabled = false,
  resetHidden = false,
}) => {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchModels = async () => {
      try {
        setLoading(true);
        const response = await modelsApi.getModels();
        setProviders(response.providers);
        setError(null);
      } catch (err) {
        console.error('Failed to fetch models:', err);
        setError('Failed to load models');
      } finally {
        setLoading(false);
      }
    };

    fetchModels();
  }, []);

  // 2026-12：帖子页记住的 gemini-flash 早已隐藏，选择框显示空白，请求却一直带着它去调，
  // 它背后的模型下线后全失败。不在列表里的旧选择改回默认模型。
  useEffect(() => {
    if (!resetHidden || loading || error || !value) return;
    if (!providers.some(provider => provider.models.some(model => model.alias === value))) onChange('');
  }, [resetHidden, loading, error, providers, value, onChange]);

  if (loading) {
    return (
      <Select disabled>
        <SelectTrigger className={className}>
          <SelectValue placeholder="加载模型中..." />
        </SelectTrigger>
      </Select>
    );
  }

  if (error) {
    return (
      <Select disabled>
        <SelectTrigger className={className}>
          <SelectValue placeholder="加载失败" />
        </SelectTrigger>
      </Select>
    );
  }

  // 只列模型名，不分来源分组。同一家供应商里多个别名指向同一个真实模型时只显示第一个；
  // 同一个模型接了不同供应商时各留一个（后端已在名字后面标上供应商）。
  // 当前选中的若是被折叠的别名，仍保留它，否则选择框会显示成空白。
  const seenModels = new Set<string>();
  const models = providers.flatMap(provider => provider.models.map(model => ({ model, provider: provider.id }))).filter(({ model, provider }) => {
    const key = `${provider}:${model.real_model || model.alias}`;
    if (seenModels.has(key) && model.alias !== value) return false;
    seenModels.add(key);
    return true;
  }).map(({ model }) => model);

  return (
    <Select value={value || 'default'} onValueChange={(val) => onChange(val === 'default' ? '' : val)} disabled={disabled}>
      <SelectTrigger className={className}>
        <div className="flex min-w-0 items-center gap-2 [&>span]:truncate">
          <Cpu className="h-3.5 w-3.5 shrink-0 text-text-muted" />
          <SelectValue placeholder="默认模型" />
        </div>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="default">默认模型</SelectItem>
        {models.map((model) => (
          <SelectItem key={model.alias} value={model.alias} disabled={!model.available}>
            {model.name}
            {!model.available && <span className="text-text-muted"> · 不可用</span>}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
};
