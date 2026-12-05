import React, { createContext, useContext, useEffect, useState, useSyncExternalStore, type PropsWithChildren } from "react";
import { AppState } from "react-native";
import { api } from "../services/apiClient";
import { AuthSession } from "../services/authSession";
import { loadBackendUrl, saveBackendUrl, secureSession } from "../services/secureSession";
import { normalizeBaseUrl } from "../services/authValidation";
import { can, mayManageUsers, type Permission } from "../types/auth";
const session = new AuthSession(api, secureSession);
function useAuthValue() {
  const state = useSyncExternalStore(session.subscribe, () => session.state);
  const [baseUrl, setBaseUrl] = useState("");
  useEffect(() => {
    let active = true;
    void loadBackendUrl().then(value => {
      if (!active) return;
      try { const base = value ? normalizeBaseUrl(value, __DEV__) : ""; api.configure(base); setBaseUrl(base); }
      catch { api.configure(""); }
      return session.restore();
    });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let checking = false;
    const check = async () => { if (checking) return; checking = true; try { await session.check(); } finally { checking = false; } };
    const sub = AppState.addEventListener("change", state => { if (state === "active") void check(); });
    const timer = setInterval(() => { if (AppState.currentState === "active") void check(); }, 60000);
    return () => { sub.remove(); clearInterval(timer); };
  }, []);
  return { ...state, baseUrl, can: (permission: Permission) => can(state.user, permission), isAdmin: mayManageUsers(state.user),
    login: (email: string, password: string) => session.login(email, password), logout: () => session.logout(), retry: () => session.restore(),
    subscribeRevocation: session.subscribeRevocation,
    configure: async (value: string) => {
      const base = normalizeBaseUrl(value, __DEV__);
      if (base !== baseUrl) { await session.logout(); await saveBackendUrl(base); api.configure(base); setBaseUrl(base); }
    },
  };
}
const Context = createContext<ReturnType<typeof useAuthValue> | null>(null);
export function AuthProvider({ children }: PropsWithChildren) { return <Context.Provider value={useAuthValue()}>{children}</Context.Provider>; }
export function useAuth() { const value = useContext(Context); if (!value) throw new Error("AuthProvider missing"); return value; }
