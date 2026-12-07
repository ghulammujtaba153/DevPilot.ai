"use client";

import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError, get, getToken, setToken } from "@/lib/api";
import { type Catalog, type Me, type Membership, type Role, ROLE_RANK } from "@/lib/types";

const ORG_KEY = "devpilot_org";

interface Session {
  ready: boolean;          // initial token check finished
  me: Me | null;
  catalog: Catalog | null;
  orgId: string | null;
  org: Membership | null;
  role: Role | null;
  isAdmin: boolean;        // admin or owner in the current org
  canOperate: boolean;     // member or higher (cancel / retry tasks)
  setOrgId: (id: string) => void;
  signIn: (token: string, preferOrg?: string | null) => Promise<void>;
  signOut: () => void;
  refreshMe: (preferOrg?: string | null) => Promise<void>;
}

const Ctx = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [me, setMe] = useState<Me | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [orgId, setOrgIdState] = useState<string | null>(null);

  const pickOrg = useCallback((m: Me, prefer?: string | null) => {
    const stored = prefer ?? window.localStorage.getItem(ORG_KEY);
    const id = m.organizations.some((o) => o.organization_id === stored) ? stored : m.organizations[0]?.organization_id ?? null;
    setOrgIdState(id);
    if (id) window.localStorage.setItem(ORG_KEY, id);
  }, []);

  const refreshMe = useCallback(async (preferOrg?: string | null) => {
    const m = await get<Me>("/me");
    setMe(m);
    pickOrg(m, preferOrg);
  }, [pickOrg]);

  useEffect(() => {
    get<Catalog>("/providers", undefined, { auth: false }).then(setCatalog).catch(() => {});
    if (!getToken()) { setReady(true); return; }
    refreshMe()
      .catch((e) => { if (e instanceof ApiError && e.status === 401) setToken(null); })
      .finally(() => setReady(true));
  }, [refreshMe]);

  const signIn = useCallback(async (token: string, preferOrg?: string | null) => {
    setToken(token.trim());
    try { await refreshMe(preferOrg); } catch (e) { setToken(null); throw e; }
  }, [refreshMe]);

  const signOut = useCallback(() => {
    // Revoke the session token server-side (best effort), then forget it locally.
    if (getToken()) api("POST", "/auth/logout").catch(() => {});
    setToken(null);
    setMe(null);
    setOrgIdState(null);
  }, []);

  const setOrgId = useCallback((id: string) => {
    setOrgIdState(id);
    window.localStorage.setItem(ORG_KEY, id);
  }, []);

  const value = useMemo<Session>(() => {
    const org = me?.organizations.find((o) => o.organization_id === orgId) ?? null;
    const role = org?.role ?? null;
    return {
      ready, me, catalog, orgId: org ? orgId : null, org, role,
      isAdmin: !!role && ROLE_RANK[role] >= ROLE_RANK.admin,
      canOperate: !!role && ROLE_RANK[role] >= ROLE_RANK.member,
      setOrgId, signIn, signOut, refreshMe,
    };
  }, [ready, me, catalog, orgId, setOrgId, signIn, signOut, refreshMe]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession(): Session {
  const s = useContext(Ctx);
  if (!s) throw new Error("useSession must be used inside SessionProvider");
  return s;
}
