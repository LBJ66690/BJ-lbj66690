import type { RunView } from "../state/runReducer";

export type Page<T> = { items: T[]; next_cursor?: string | null };
export type Owner = { id: string; username: string; csrf_token: string };
export type Conversation = { id: string; title: string; created_at: string; last_message_at?: string };
export type Message = { id: string; role: "user" | "assistant"; content: string; created_at: string };
export type Run = {
  run_id: string;
  conversation_id?: string;
  trip_context_id?: number;
  message_id?: string;
  assistant_message_id?: string;
  created_at?: string;
  state: RunView["state"];
  result: RunView["result"];
  can_regenerate?: boolean;
  task_snapshot?: { task_type?: string; trip_context_id?: number };
};
export type Trip = {
  trip_id: string; revision: number; title?: string; destination?: string; start_date?: string;
  end_date?: string; days?: number; pending_count?: number; timeline?: unknown;
};
export type TripRef = { trip_id: string; revision: number };
export type Conditions = {
  version: number;
  trip_context_id?: number;
  trip_ref?: TripRef | null;
  suggestion_states?: Record<string, string>;
  slots: Record<string, { value: unknown; source?: string; confirmed_input?: boolean }>;
  waiting_choice?: { run_id: string; options: { id: string }[]; status: string; expires_at: string } | null;
};

