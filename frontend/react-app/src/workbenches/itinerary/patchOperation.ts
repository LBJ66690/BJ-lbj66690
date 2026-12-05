import type { Proposal } from "./model";

export type Patch = {
  proposal: Proposal; key: string; conversationId?: string;
  pending?: boolean; canRetry?: boolean; restored?: boolean;
};

const identifier = /^[a-zA-Z0-9_.:-]{1,128}$/;
const patchPrefix = "travel.react.itinerary.patch:";
const savePrefix = "travel.react.itinerary.save:";

export function patchOperationKey(owner: string, conversation: string, trip: string | undefined) {
  return trip ? patchPrefix + JSON.stringify([owner, conversation, trip]) : undefined;
}

export const draftSaveKey = (owner: string, draft: string) => savePrefix + owner + ":" + draft;

export function clearItinerarySession(owner: string) {
  const ownPatch = patchPrefix + "[" + JSON.stringify(owner) + ",";
  const ownSave = savePrefix + owner + ":";
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index);
      if (key?.startsWith(ownPatch) || key?.startsWith(ownSave)) sessionStorage.removeItem(key);
    }
  } catch { /* Session storage may be blocked by browser settings. */ }
}

export function retainAttempt(storageKey: string | undefined, patch: Patch) {
  if (!storageKey) return;
  const { proposal, key, conversationId } = patch;
  try {
    sessionStorage.setItem(storageKey, JSON.stringify({
      key, proposalId: proposal.proposal_id, tripId: proposal.trip_id, revision: proposal.base_revision,
      expiresAt: proposal.expires_at, conversationScoped: Boolean(conversationId),
    }));
  } catch { /* The active page still tracks this operation if storage is unavailable. */ }
}

export function readAttempt(storageKey: string | undefined, tripId: string | undefined, conversationId: string): Patch | undefined {
  if (!storageKey || !tripId) return;
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    if (!value || value.tripId !== tripId || typeof value.key !== "string" || !identifier.test(value.key) ||
        typeof value.proposalId !== "string" || !identifier.test(value.proposalId) ||
        !Number.isSafeInteger(value.revision) || value.revision < 1 ||
        typeof value.expiresAt !== "string" || !Number.isFinite(Date.parse(value.expiresAt))) return;
    return {
      key: value.key,
      proposal: {
        kind: "patch_preview", proposal_id: value.proposalId, trip_id: tripId,
        base_revision: value.revision, expires_at: value.expiresAt,
      },
      conversationId: value.conversationScoped === true ? conversationId : undefined,
      pending: true, restored: true,
    };
  } catch { /* Missing or invalid metadata cannot authorize a retry. */ }
}

export function clearAttempt(storageKey: string | undefined, key: string) {
  if (!storageKey) return;
  try {
    if (JSON.parse(sessionStorage.getItem(storageKey) ?? "null")?.key === key) sessionStorage.removeItem(storageKey);
  } catch { /* Ignore unavailable storage. */ }
}
