import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { ChatTurn } from './api';
import { renameStorageKey } from '@/shared/storageKeys';

interface ChatState {
  /** 当前打开的会话；会话本身存在服务器上 */
  currentId: string | null;
  /** 空字符串表示自动选模，非空表示手动固定的模型 */
  model: string;
  /** 联网搜索：开着时模型自己决定要不要搜 */
  webSearch: boolean;
  draft: string;
  /** 旧版存在浏览器里的那段对话；第一次打开新版时导入成一个会话，然后清空 */
  messages: ChatTurn[];
  setCurrentId: (id: string | null) => void;
  setModel: (model: string) => void;
  setWebSearch: (on: boolean) => void;
  setDraft: (draft: string) => void;
  clearLegacy: () => void;
}

export const DEFAULT_CHAT_MODEL = '';

const STORAGE_KEY = 'translation-tools-chat';
renameStorageKey('momo-tools-chat', STORAGE_KEY);

export const useChatStore = create<ChatState>()(
  persist(
    set => ({
      currentId: null,
      model: DEFAULT_CHAT_MODEL,
      webSearch: true,
      draft: '',
      messages: [],
      setCurrentId: currentId => set({ currentId }),
      setModel: model => set({ model }),
      setWebSearch: webSearch => set({ webSearch }),
      setDraft: draft => set({ draft }),
      clearLegacy: () => set({ messages: [] }),
    }),
    {
      name: STORAGE_KEY,
      version: 1,
      migrate: persisted => {
        // 旧版会自动存入 Neon，无法区分是否手选。只在首次升级时恢复自动模式。
        const saved = persisted as Partial<ChatState>;
        return { ...saved, model: saved.model === 'gemini-4-hydrogen' ? saved.model : DEFAULT_CHAT_MODEL };
      },
    }
  )
);
