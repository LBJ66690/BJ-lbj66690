export const REASONING_EFFORTS = ["", "low", "medium", "high", "xhigh", "max"] as const;
export type ReasoningEffort = typeof REASONING_EFFORTS[number];

type EnterKey = Readonly<{
  key: string;
  keyCode?: number;
  isComposing?: boolean;
  shiftKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  metaKey?: boolean;
}>;

export function shouldSendOnEnter(event: EnterKey, composing: boolean): boolean {
  return event.key === "Enter" && !composing && !event.isComposing && event.keyCode !== 229 &&
    !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey;
}

export function safeLink(value: string): string | undefined {
  if (!/^https?:\/\//i.test(value) || /[\\\u0000-\u0020\u007f]/.test(value)) return undefined;
  try {
    const url = new URL(value);
    return !url.username && !url.password ? url.href : undefined;
  } catch {
    return undefined;
  }
}

export function sameConversationRun<T extends { scope: { conversationId: string } }>(
  conversationId: string | null, run: T | null | undefined,
): T | null {
  return conversationId && run?.scope.conversationId === conversationId ? run : null;
}
