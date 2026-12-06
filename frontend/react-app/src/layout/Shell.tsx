import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent, ReactNode } from "react";
import { conversationTitle, groupConversations } from "./sidebarHistory";
import type { SidebarConversation } from "./sidebarHistory";
import "../styles/tokens.css";
import "./shell.css";

export type { SidebarConversation } from "./sidebarHistory";

export type Theme = "light" | "dark" | "system";

export type SidebarTrip = Readonly<{
  trip_id: string;
  revision: number;
  title?: string;
  destination?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  days?: number;
  pending_count?: number;
}>;

export type SidebarProps = {
  conversations: readonly SidebarConversation[];
  trips: readonly SidebarTrip[];
  activeConversationId: string | null;
  activeTripId: string | null;
  activeTripRevision?: number | null;
  title?: string;
  user: { username: string };
  theme: Theme;
  headerActions?: ReactNode;
  hasMoreConversations?: boolean;
  hasMoreTrips?: boolean;
  loadingMoreConversations?: boolean;
  loadingMoreTrips?: boolean;
  onCreateConversation: () => void;
  onOpenConversation: (id: string) => void;
  onRenameConversation: (id: string, title: string) => void | Promise<void>;
  onDeleteConversation: (id: string) => void | Promise<void>;
  onOpenTrip: (id: string) => void;
  onOpenPendingPlan?: () => void;
  onLoadMoreConversations?: () => void;
  onLoadMoreTrips?: () => void;
  onThemeChange: (theme: Theme) => void;
  onLogout: () => void;
};

const COMPACT_QUERY = "(max-width: 768px)";
const FOCUSABLE = "button:not([disabled]), input:not([disabled]), select:not([disabled]), summary, a[href]";

function tripTitle(trip: SidebarTrip): string {
  return trip.title?.trim() || trip.destination?.trim() || "已保存的行程";
}

function tripDetail(trip: SidebarTrip): string {
  const dates = trip.start_date && trip.end_date && trip.start_date !== trip.end_date
    ? [trip.start_date, trip.end_date].join(" 至 ")
    : trip.start_date || trip.end_date;
  const details = [
    dates,
    typeof trip.days === "number" && trip.days > 0 ? trip.days + " 天" : null,
    typeof trip.pending_count === "number" && trip.pending_count > 0 ? trip.pending_count + " 项待核实" : null,
  ];
  return details.filter(Boolean).join(" · ") || "已保存";
}

export function Shell(props: SidebarProps & { children: ReactNode }) {
  const {
    conversations, trips, activeConversationId, activeTripId, activeTripRevision, title,
    user, theme, children, headerActions, hasMoreConversations, hasMoreTrips, loadingMoreConversations,
    loadingMoreTrips, onCreateConversation, onOpenConversation, onRenameConversation,
    onDeleteConversation, onOpenTrip, onLoadMoreConversations, onLoadMoreTrips, onThemeChange, onLogout,
  } = props;
  const sidebarId = useId();
  const searchId = useId();
  const historyTitleId = useId();
  const themeId = useId();
  const openButton = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const sidebar = useRef<HTMLElement>(null);
  const main = useRef<HTMLElement>(null);
  const [compact, setCompact] = useState(() => typeof window !== "undefined" && window.matchMedia(COMPACT_QUERY).matches);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [actionsId, setActionsId] = useState<string | null>(null);
  const [rename, setRename] = useState<{ id: string; title: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const groups = groupConversations(conversations, query);
  const activeConversation = conversations.find(conversation => conversation.id === activeConversationId);
  const mainTitle = title?.trim() || (activeConversation ? conversationTitle(activeConversation) : "旅行对话");

  useEffect(() => {
    const media = window.matchMedia(COMPACT_QUERY);
    const update = () => {
      setCompact(media.matches);
      if (!media.matches) setDrawerOpen(false);
    };
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const background = main.current;
    if (!compact || !drawerOpen || !background) return;
    background.inert = true;
    closeButton.current?.focus();
    return () => {
      background.inert = false;
      if (window.matchMedia(COMPACT_QUERY).matches) openButton.current?.focus();
    };
  }, [compact, drawerOpen]);

  function handleDrawerKeyboard(event: KeyboardEvent<HTMLElement>) {
    if (!compact || !drawerOpen) return;
    if (event.key === "Escape") {
      event.preventDefault();
      setDrawerOpen(false);
    } else if (event.key === "Tab") {
      const controls = Array.from(sidebar.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])
        .filter(control => control.getClientRects().length);
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
  }

  function navigate(action: () => void) {
    setActionsId(null);
    setRename(null);
    setError("");
    setDrawerOpen(false);
    action();
  }

  async function submitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!rename || !rename.title.trim() || busyId) return;
    setBusyId(rename.id);
    setError("");
    try {
      await onRenameConversation(rename.id, rename.title.trim());
      setRename(null);
      setActionsId(null);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "对话名称暂时无法保存。");
    } finally {
      setBusyId(null);
    }
  }

  async function deleteConversation(conversation: SidebarConversation) {
    if (busyId || !window.confirm("删除对话“" + conversationTitle(conversation) + "”？已保存的行程仍可在我的行程查看。")) return;
    setBusyId(conversation.id);
    setError("");
    try {
      await onDeleteConversation(conversation.id);
      setActionsId(null);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "对话暂时无法删除。");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="trip-shell" data-theme={theme} data-drawer-open={compact && drawerOpen || undefined}>
      {compact && drawerOpen && <button className="trip-shell-backdrop" type="button" tabIndex={-1}
        aria-label="关闭侧栏" onClick={() => setDrawerOpen(false)} />}
      <aside id={sidebarId} ref={sidebar} className="trip-sidebar"
        role={compact ? "dialog" : undefined} aria-modal={compact && drawerOpen ? true : undefined}
        aria-label="会话与行程" onKeyDown={handleDrawerKeyboard}>
        <div className="trip-sidebar-top">
          <div className="trip-sidebar-brand">
            <span>贵州旅行助手</span>
            <button className="trip-sidebar-close" type="button" aria-label="关闭侧栏" ref={closeButton}
              onClick={() => setDrawerOpen(false)}>×</button>
          </div>
          <button className="trip-sidebar-create" type="button" onClick={() => navigate(onCreateConversation)}>
            <span aria-hidden="true">＋</span> 新建对话
          </button>
          <label className="trip-sidebar-field">
            <span>搜索对话</span>
            <input type="search" autoComplete="off" placeholder="输入标题"
              aria-describedby={searchId} value={query} onChange={event => setQuery(event.target.value)} />
          </label>
          <small id={searchId} className="trip-sidebar-help">仅搜索已加载的对话标题。</small>
        </div>
        <div className="trip-sidebar-scroll">
          <details className="trip-sidebar-trips" open>
            <summary>我的行程</summary>
            {trips.length === 0 && !props.onOpenPendingPlan && <p className="trip-sidebar-empty">暂无已保存的行程</p>}
            <ul className="trip-sidebar-list">
              {props.onOpenPendingPlan && <li>
                <button type="button" className="trip-sidebar-item"
                  onClick={() => navigate(() => props.onOpenPendingPlan?.())}>
                  <span className="trip-sidebar-title">当前对话的行程草案</span>
                  <small className="trip-sidebar-meta">待确认保存</small>
                </button>
              </li>}
              {trips.map(trip => {
                const selected = activeTripId === trip.trip_id &&
                  (activeTripRevision == null || activeTripRevision === trip.revision);
                return (
                  <li key={trip.trip_id} data-selected={selected || undefined}>
                    <button type="button" className="trip-sidebar-item" aria-current={selected ? "true" : undefined}
                      onClick={() => navigate(() => onOpenTrip(trip.trip_id))} title={tripTitle(trip)}>
                      <span className="trip-sidebar-title">{tripTitle(trip)}</span>
                      <small className="trip-sidebar-meta">{tripDetail(trip)}</small>
                    </button>
                  </li>
                );
              })}
            </ul>
            {hasMoreTrips && onLoadMoreTrips && <button type="button" className="trip-sidebar-more"
              onClick={onLoadMoreTrips} disabled={loadingMoreTrips}>
              {loadingMoreTrips ? "正在加载行程…" : "加载更多行程"}
            </button>}
          </details>

          <nav className="trip-sidebar-history" aria-labelledby={historyTitleId}>
            <h2 id={historyTitleId}>历史对话</h2>
            {groups.length === 0 && <p className="trip-sidebar-empty">
              {query.trim() ? "已加载的对话中没有匹配标题" : "还没有对话"}
            </p>}
            {groups.map(group => (
              <section key={group.label} aria-label={group.label}>
                <h3>{group.label}</h3>
                <ul className="trip-sidebar-list">
                  {group.items.map(conversation => {
                    const selected = activeConversationId === conversation.id;
                    const expanded = actionsId === conversation.id;
                    const label = conversationTitle(conversation);
                    return (
                      <li key={conversation.id} data-selected={selected || undefined}>
                        <div className="trip-sidebar-row">
                          <button type="button" className="trip-sidebar-item" title={label}
                            aria-current={selected ? "true" : undefined}
                            onClick={() => navigate(() => onOpenConversation(conversation.id))}>
                            <span className="trip-sidebar-title">{label}</span>
                          </button>
                          <button type="button" className="trip-sidebar-actions" aria-expanded={expanded}
                            aria-label={"更多操作：" + label} onClick={() => {
                              setActionsId(expanded ? null : conversation.id);
                              setRename(null);
                              setError("");
                            }}>⋯</button>
                        </div>
                        {expanded && (rename?.id === conversation.id ? (
                          <form className="trip-sidebar-rename" onSubmit={submitRename}>
                            <label className="trip-sidebar-field">
                              <span>对话名称</span>
                              <input autoFocus value={rename.title} maxLength={200} required
                                onChange={event => setRename({ id: conversation.id, title: event.target.value })} />
                            </label>
                            <div className="trip-sidebar-row-controls">
                              <button type="submit" disabled={Boolean(busyId) || !rename.title.trim()}>保存</button>
                              <button type="button" disabled={Boolean(busyId)} onClick={() => {
                                setRename(null);
                                setError("");
                              }}>取消</button>
                            </div>
                          </form>
                        ) : (
                          <div className="trip-sidebar-row-controls">
                            <button type="button" disabled={Boolean(busyId)}
                              onClick={() => setRename({ id: conversation.id, title: label })}>重命名</button>
                            <button type="button" className="trip-sidebar-danger" disabled={Boolean(busyId)}
                              onClick={() => { void deleteConversation(conversation); }}>删除</button>
                          </div>
                        ))}
                        {expanded && error && <p className="trip-sidebar-error" role="alert">{error}</p>}
                      </li>
                    );
                  })}
                </ul>
              </section>
            ))}
            {hasMoreConversations && onLoadMoreConversations && <button type="button" className="trip-sidebar-more"
              onClick={onLoadMoreConversations} disabled={loadingMoreConversations}>
              {loadingMoreConversations ? "正在加载对话…" : "加载更多对话"}
            </button>}
          </nav>
        </div>

        <footer className="trip-sidebar-footer">
          <div className="trip-sidebar-account">
            <span className="trip-sidebar-title" title={user.username}>{user.username}</span>
            <button type="button" onClick={onLogout}>退出登录</button>
          </div>
          <div className="trip-sidebar-theme">
            <label htmlFor={themeId}>外观</label>
            <select id={themeId} value={theme} onChange={event => onThemeChange(event.target.value as Theme)}>
              <option value="system">跟随系统</option>
              <option value="light">浅色</option>
              <option value="dark">深色</option>
            </select>
          </div>
        </footer>
      </aside>
      <main ref={main} className="trip-shell-main">
        <header className="trip-shell-header">
          <button className="trip-sidebar-toggle" type="button" aria-label="打开侧栏" aria-controls={sidebarId}
            aria-expanded={compact && drawerOpen} ref={openButton} onClick={() => setDrawerOpen(true)}>
            <span aria-hidden="true" />
          </button>
          <h1 title={mainTitle}>{mainTitle}</h1>
          {headerActions && <div className="trip-shell-actions">{headerActions}</div>}
        </header>
        <div className="trip-shell-content">{children}</div>
      </main>
    </div>
  );
}

export default Shell;