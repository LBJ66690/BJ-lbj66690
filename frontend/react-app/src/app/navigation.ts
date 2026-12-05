export function legacyChat(conversationId?: string, extras?: { tool?: string; trip?: { trip_id: string; revision: number } }) {
  const query = new URLSearchParams();
  if (conversationId) query.set("conversation", conversationId);
  if (extras?.tool) query.set("tool", extras.tool);
  if (extras?.trip) {
    query.set("trip", extras.trip.trip_id);
    query.set("revision", String(extras.trip.revision));
  }
  return "/chat" + (query.size ? "?" + query : "");
}

