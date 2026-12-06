import type { SlashCommand } from './types';

/** 输入框里正在打一条指令（单行、以 / 开头、还没打空格）时返回已打的部分，否则 null。 */
export function slashQuery(message: string): string | null {
  return /^\/[^\s/]*$/.test(message) ? message.toLowerCase() : null;
}

/** 按已打的部分过滤：名字开头匹配的排前面，其次是「-」后面某一段开头匹配的（/dev 找到 /server-dev）。 */
export function filterCommands(commands: SlashCommand[], query: string): SlashCommand[] {
  const seen = new Set<string>();
  const unique = commands.filter(command => !seen.has(command.name) && seen.add(command.name));
  const prefix = unique.filter(command => command.name.startsWith(query));
  const word = query.slice(1);
  const inside = word
    ? unique.filter(command => !command.name.startsWith(query) && command.name.slice(1).split('-').some(part => part.startsWith(word)))
    : [];
  return [...prefix, ...inside];
}

/** 选中后：skill 要跟上任务说明，先填进输入框；其余指令直接发（/model、/effort 会回一张带选项的卡）。 */
export function pickAction(command: SlashCommand): 'insert' | 'send' {
  return command.route === 'skill' ? 'insert' : 'send';
}
