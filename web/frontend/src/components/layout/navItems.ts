import {
  Clapperboard, FileText, ListChecks, MessageCircle, MessageSquare, Newspaper, Sparkles, Wrench,
  type LucideIcon,
} from 'lucide-react';

export interface NavItem {
  path: string;
  label: string;
  icon: LucideIcon;
  hint?: string;
  remember?: boolean;
}

// 主菜单和独立文章编辑器共用入口，工作台首页始终指向待办清单。
export const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: '手动翻译',
    items: [
      { path: '/post', label: '帖子翻译', icon: MessageSquare, hint: '短文与草稿' },
      { path: '/articles', label: '文章', icon: Newspaper, hint: '导入与精翻' },
      { path: '/media', label: '音视频', icon: Clapperboard, hint: '字幕与文案', remember: true },
    ],
  },
  {
    label: '写作辅助',
    items: [
      { path: '/wechat', label: '微信排版', icon: FileText, hint: '公众号排版' },
      { path: '/tools', label: '工具箱', icon: Wrench, hint: '聊天与实用工具' },
      { path: '/skills', label: 'Agent', icon: Sparkles, hint: '运行技能', remember: true },
    ],
  },
];

export const SLACK_ITEM: NavItem = {
  path: '/slack', label: 'Slack', icon: MessageCircle, hint: '消息与讨论', remember: true,
};

export const NAV_ITEMS: NavItem[] = [
  { path: '/workbench', label: '工作台', icon: ListChecks },
  ...NAV_GROUPS.flatMap(group => group.items),
  SLACK_ITEM,
];

// 旧版项目、关联素材和编辑页与新待办共用 /workbench。
export function isClassicDesk(params: URLSearchParams) {
  return ['classic', 'p', 'pick', 'channel', 'thread', 'target', 'stage', 'tab'].some(key => params.has(key));
}
