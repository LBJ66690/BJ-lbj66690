export type SidebarConversation = Readonly<{
  id: string;
  title: string;
  created_at: string;
  updated_at?: string;
  last_message_at?: string;
  first_user_text?: string;
}>;

const shanghaiDate = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

function activityTime(conversation: SidebarConversation): number {
  const activity = [conversation.updated_at, conversation.last_message_at]
    .map(value => value ? Date.parse(value) : NaN)
    .filter(Number.isFinite);
  return activity.length ? Math.max(...activity) : Date.parse(conversation.created_at);
}

export function conversationTitle(conversation: SidebarConversation): string {
  const savedTitle = conversation.title.trim();
  if (savedTitle) return savedTitle;
  const excerpt = conversation.first_user_text?.trim().replace(/\s+/g, " ");
  if (!excerpt) return "新对话";
  const characters = Array.from(excerpt);
  return characters.length > 32 ? characters.slice(0, 32).join("") + "…" : excerpt;
}

const searchText = (value: string) => value.trim().normalize("NFKC").toLocaleLowerCase("zh-CN");

export function groupConversations(conversations: readonly SidebarConversation[], query: string, now = new Date()) {
  const needle = searchText(query);
  const today = shanghaiDate.format(now);
  const yesterday = shanghaiDate.format(now.getTime() - 86_400_000);
  const groups = ["今天", "昨天", "更早"].map(label => ({ label, items: [] as SidebarConversation[] }));
  const ordered = conversations
    .filter(conversation => searchText(conversationTitle(conversation)).includes(needle))
    .map(conversation => ({ conversation, time: activityTime(conversation) }))
    .sort((left, right) => (Number.isFinite(right.time) ? right.time : -Infinity) -
      (Number.isFinite(left.time) ? left.time : -Infinity));

  for (const { conversation, time } of ordered) {
    const date = Number.isFinite(time) ? shanghaiDate.format(time) : "";
    const group = date === today ? groups[0] : date === yesterday ? groups[1] : groups[2];
    group.items.push(conversation);
  }
  return groups.filter(group => group.items.length > 0);
}