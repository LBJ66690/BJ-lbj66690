import { createContext, useContext, useEffect, useMemo, useReducer, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, createApi, describeError, type Api } from "../api/client";
import type { Owner } from "../api/types";
import { clearItinerarySession } from "../workbenches/itinerary/patchOperation";

const Session = createContext<{ owner: Owner; api: Api; logout: () => Promise<void> } | null>(null);
type Auth = { loading: boolean; owner: Owner | null; error?: string };
const AUTH_EVENT = "travel.auth.changed";

function notifyAccountChange() {
  try { localStorage.setItem(AUTH_EVENT, crypto.randomUUID()); } catch { /* Optional cross-tab signal. */ }
}

export function useSession() {
  const session = useContext(Session);
  if (!session) throw Error("Missing session");
  return session;
}

export function AuthBoundary({ children }: { children: ReactNode }) {
  const [auth, dispatch] = useReducer((_old: Auth, next: Auth) => next, { loading: true, owner: null });
  const [check, recheck] = useState(0);
  const [register, setRegister] = useState(false);
  const [saving, setSaving] = useState(false);
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const probe = useRef<AbortController | undefined>(undefined);
  const previousOwner = useRef<string | undefined>(undefined);
  const owner = auth.owner;
  const currentToken = useRef(owner?.csrf_token);
  currentToken.current = owner?.csrf_token;
  const api = useMemo(() => createApi(owner?.csrf_token, () => {
    if (owner?.csrf_token === currentToken.current) {
      if (owner) clearItinerarySession(owner.id);
      dispatch({ loading: false, owner: null, error: "登录已过期，请重新登录。" });
    }
  }), [owner?.csrf_token]);

  function activate(next: Owner) {
    if (previousOwner.current && previousOwner.current !== next.id) {
      clearItinerarySession(previousOwner.current);
      navigateRef.current("/", { replace: true });
    }
    previousOwner.current = next.id;
    dispatch({ loading: false, owner: next });
  }

  useEffect(() => {
    function verify(clear: boolean) {
      if (clear) dispatch({ loading: true, owner: null });
      probe.current?.abort();
      const controller = probe.current = new AbortController();
      void createApi()<Owner>("/auth/me", { signal: controller.signal }).then(next => {
        if (!controller.signal.aborted) activate(next);
      }, error => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401 && previousOwner.current) {
          clearItinerarySession(previousOwner.current);
        }
        dispatch({ loading: false, owner: null,
          ...(error instanceof ApiError && error.status === 401 ? {} : { error: describeError(error) }) });
      });
    }
    const storage = (event: StorageEvent) => { if (event.key === AUTH_EVENT) verify(true); };
    const focus = () => { if (!document.hidden) verify(false); };
    const restored = (event: PageTransitionEvent) => { if (event.persisted) verify(true); };
    window.addEventListener("storage", storage);
    window.addEventListener("focus", focus);
    window.addEventListener("pageshow", restored);
    document.addEventListener("visibilitychange", focus);
    verify(false);
    return () => {
      probe.current?.abort();
      window.removeEventListener("storage", storage);
      window.removeEventListener("focus", focus);
      window.removeEventListener("pageshow", restored);
      document.removeEventListener("visibilitychange", focus);
    };
  }, [check]);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const form = new FormData(event.currentTarget);
    setSaving(true);
    try {
      const owner = await createApi()<Owner>(register ? "/auth/register" : "/auth/login", {
        method: "POST", body: { username: form.get("username"), password: form.get("password") },
      });
      probe.current?.abort();
      activate(owner);
      notifyAccountChange();
    } catch (error) {
      dispatch({ loading: false, owner: null, error: error instanceof ApiError && error.status === 401
        ? "账号或密码不正确。" : describeError(error) });
    } finally { setSaving(false); }
  }

  async function logout() {
    await api("/auth/logout", { method: "POST", body: {} });
    if (owner) clearItinerarySession(owner.id);
    probe.current?.abort();
    dispatch({ loading: false, owner: null });
    notifyAccountChange();
  }

  if (owner) return <Session.Provider value={{ owner, api, logout }} key={owner.id}>{children}</Session.Provider>;
  if (auth.loading) return <main className="auth-screen"><p role="status">正在读取会话…</p></main>;
  return <main className="auth-screen">
    <form className="auth-card" onSubmit={login}>
      <h1>黔游</h1>
      <p>登录后继续你的贵州旅行对话和已保存行程。</p>
      {auth.error && <p role="alert">{auth.error}</p>}
      <label>账号<input name="username" required autoComplete="username" /></label>
      <label>密码<input name="password" type="password" required autoComplete={register ? "new-password" : "current-password"} /></label>
      <button type="submit" className="primary-button" disabled={saving}>{register ? "注册并登录" : "登录"}</button>
      <button type="button" onClick={() => setRegister(!register)}>{register ? "已有账号" : "注册账号"}</button>
      {auth.error && <button type="button" onClick={() => {
        dispatch({ owner: null, loading: true }); recheck(check + 1);
      }}>重查登录状态</button>}
    </form>
  </main>;
}

