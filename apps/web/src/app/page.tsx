"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  BookOpen,
  LogOut,
  Menu,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  User,
  X,
} from "lucide-react";
import { AuditLogsView } from "@/components/control-plane/audit-logs-view";
import { HitlQueueView } from "@/components/control-plane/hitl-queue-view";
import { KnowledgeBaseView } from "@/components/control-plane/knowledge-base-view";
import { KpiStrip } from "@/components/control-plane/kpi-strip";
import { LoginScreen } from "@/components/control-plane/login-screen";
import { ShadowEvalsView } from "@/components/control-plane/shadow-evals-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  ApiError,
  drainQueue,
  fetchDashboardData,
  fetchHealth,
  loginOperator,
  submitHitlDecision,
  type AuditLog,
  type ControlPlaneMetrics,
  type HealthStatus,
  type HitlItem,
  type ShadowRun,
} from "@/lib/api";
import {
  clearCognitoSession,
  completeGoogleSignIn,
  getCognitoUsername,
  signOutCognito,
} from "@/lib/cognito";

type NavTab = "hitl" | "shadow" | "audit" | "kb";

const NAV_ITEMS: {
  id: NavTab;
  label: string;
  title: string;
  description: string;
  icon: typeof Activity;
}[] = [
  {
    id: "hitl",
    label: "HITL Queue",
    title: "HITL Approval Queue",
    description: "Inspect, edit, and approve interrupted LangGraph tool calls",
    icon: Activity,
  },
  {
    id: "shadow",
    label: "Shadow Evals",
    title: "Shadow Model Comparison",
    description: "Compare primary and shadow model latency, cost, and quality",
    icon: Sparkles,
  },
  {
    id: "audit",
    label: "Security & Audit",
    title: "Security & Audit Log",
    description: "Immutable trail of security gate decisions and operator actions",
    icon: ShieldAlert,
  },
  {
    id: "kb",
    label: "Knowledge Base",
    title: "Knowledge Base",
    description: "Search RBAC-scoped hybrid RAG chunks and ingest documents",
    icon: BookOpen,
  },
];

export default function ControlPlanePage() {
  const [token, setToken] = useState<string>("");
  const [operatorName, setOperatorName] = useState<string>("admin");
  const [authError, setAuthError] = useState<string>("");
  const [isLoggingIn, setIsLoggingIn] = useState<boolean>(false);
  const [activeTab, setActiveTab] = useState<NavTab>("hitl");
  const [mobileNavOpen, setMobileNavOpen] = useState<boolean>(false);

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthError, setHealthError] = useState<boolean>(false);

  const [hitlItems, setHitlItems] = useState<HitlItem[]>([]);
  const [shadowRuns, setShadowRuns] = useState<ShadowRun[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [metrics, setMetrics] = useState<ControlPlaneMetrics | null>(null);

  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [isDraining, setIsDraining] = useState<boolean>(false);
  const [banner, setBanner] = useState<{
    type: "info" | "error";
    text: string;
  } | null>(null);

  const checkHealth = useCallback(async () => {
    try {
      const h = await fetchHealth();
      setHealth(h);
      setHealthError(false);
    } catch {
      setHealth(null);
      setHealthError(true);
    }
  }, []);

  const handleSignOut = useCallback(() => {
    if (typeof window !== "undefined") {
      signOutCognito();
    }
    setToken("");
    setHitlItems([]);
    setShadowRuns([]);
    setAuditLogs([]);
    setMetrics(null);
  }, []);

  const loadDashboard = useCallback(
    async (jwt: string) => {
      setIsRefreshing(true);
      try {
        const data = await fetchDashboardData(jwt);
        setHitlItems(data.hitlItems);
        setShadowRuns(data.shadowRuns);
        setAuditLogs(data.auditLogs);
        setMetrics(data.metrics);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleSignOut();
          setAuthError("Session expired. Please sign in again.");
          return;
        }
        setBanner({
          type: "error",
          text:
            err instanceof Error
              ? err.message
              : "Failed to load dashboard data from API.",
        });
      } finally {
        setIsRefreshing(false);
      }
    },
    [handleSignOut]
  );

  useEffect(() => {
    let active = true;
    const url = new URL(window.location.href);
    const hasCallback =
      url.searchParams.has("code") ||
      url.searchParams.has("error") ||
      url.searchParams.has("error_description");
    const callback = hasCallback ? completeGoogleSignIn(url.toString()) : null;
    const clearCallbackUrl = () => {
      if (!hasCallback) return;
      for (const key of ["code", "state", "error", "error_description"]) {
        url.searchParams.delete(key);
      }
      window.history.replaceState(null, "", url.pathname + url.search);
    };
    if (hasCallback) {
      sessionStorage.removeItem("opspilot_jwt");
      sessionStorage.removeItem("opspilot_user");
    }

    void (async () => {
      if (hasCallback) {
        setIsLoggingIn(true);
      }
      try {
        await checkHealth();
        if (!active) return;

        if (callback) {
          try {
            const tokens = await callback;
            clearCallbackUrl();
            if (!active || !tokens) return;
            const username = getCognitoUsername(tokens.id_token);
            sessionStorage.setItem("opspilot_jwt", tokens.id_token);
            sessionStorage.setItem("opspilot_user", username);
            setOperatorName(username);
            setToken(tokens.id_token);
            setAuthError("");
            await loadDashboard(tokens.id_token);
          } catch (err) {
            clearCallbackUrl();
            clearCognitoSession();
            if (!active) return;
            setAuthError(
              err instanceof Error ? err.message : "Failed to verify Google sign-in."
            );
          }
          return;
        }

        const saved = sessionStorage.getItem("opspilot_jwt");
        const savedUser = sessionStorage.getItem("opspilot_user");
        if (savedUser) setOperatorName(savedUser);
        if (saved) {
          setToken(saved);
          await loadDashboard(saved);
        }
      } finally {
        if (active && hasCallback) {
          setIsLoggingIn(false);
        }
      }
    })();

    return () => {
      active = false;
    };
  }, [checkHealth, loadDashboard]);

  async function handleLocalLogin(username: string, password: string) {
    setAuthError("");
    setIsLoggingIn(true);
    try {
      const data = await loginOperator(username, password);
      sessionStorage.setItem("opspilot_jwt", data.access_token);
      sessionStorage.setItem("opspilot_user", data.username);
      setOperatorName(data.username);
      setToken(data.access_token);
      setBanner(null);
      await loadDashboard(data.access_token);
    } catch (err) {
      setAuthError(
        err instanceof Error ? err.message : "Unable to reach FastAPI backend."
      );
    } finally {
      setIsLoggingIn(false);
    }
  }

  async function handleDecision(
    id: string,
    payload: {
      decision: "approved" | "rejected";
      edited_payload?: Record<string, unknown>;
      reason?: string;
    }
  ) {
    if (!token) return;
    await submitHitlDecision(token, id, payload);
    setBanner({
      type: "info",
      text: `Action ${payload.decision}. Audit log updated.`,
    });
    await loadDashboard(token);
  }

  async function handleDrain() {
    if (!token) return;
    setIsDraining(true);
    setBanner(null);
    try {
      const res = await drainQueue(token);
      const processed = res.processed ?? 0;
      setBanner({
        type: "info",
        text: `Queue drain completed (${processed} job${processed === 1 ? "" : "s"} processed).`,
      });
      await loadDashboard(token);
    } catch (err) {
      setBanner({
        type: "error",
        text: err instanceof Error ? err.message : "Queue drain failed.",
      });
    } finally {
      setIsDraining(false);
    }
  }

  if (!token) {
    return (
      <LoginScreen
        authError={authError}
        onLocalLogin={handleLocalLogin}
        isSubmitting={isLoggingIn}
      />
    );
  }

  const pendingCount = hitlItems.filter((i) => i.status === "pending").length;
  const activeMeta = NAV_ITEMS.find((n) => n.id === activeTab) ?? NAV_ITEMS[0];
  const dbConnected = health?.database === "connected";

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between bg-sidebar px-3 py-4">
      <div className="space-y-5">
        {/* Brand */}
        <div className="flex items-center justify-between px-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-primary text-primary-foreground">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <div>
              <p className="text-sm font-semibold tracking-tight text-foreground">
                OpsPilot
              </p>
              <p className="text-[11px] text-muted-foreground">Control Plane</p>
            </div>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-7 w-7 md:hidden"
            onClick={() => setMobileNavOpen(false)}
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        {/* Live Status */}
        <div className="flex items-center justify-between rounded-md border border-border bg-slate-50/80 px-2.5 py-1.5 text-xs">
          <span className="flex items-center gap-1.5 font-medium text-foreground">
            <span
              className={`h-2 w-2 rounded-full ${
                healthError
                  ? "bg-rose-500"
                  : dbConnected
                    ? "bg-emerald-500"
                    : "bg-amber-500"
              }`}
            />
            {healthError
              ? "API Offline"
              : dbConnected
                ? "Live"
                : "DB Degraded"}
          </span>
          <span className="font-mono text-[11px] text-muted-foreground">v0.1.0</span>
        </div>

        {/* Navigation */}
        <nav className="space-y-1" aria-label="Control Plane sections">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  setActiveTab(id);
                  setMobileNavOpen(false);
                }}
                className={`flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left text-sm font-medium transition-colors ${
                  active
                    ? "bg-emerald-50 text-emerald-900"
                    : "text-muted-foreground hover:bg-slate-100 hover:text-foreground"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon
                    className={`h-4 w-4 ${
                      active ? "text-primary" : "text-muted-foreground"
                    }`}
                  />
                  {label}
                </span>
                {id === "hitl" && pendingCount > 0 && (
                  <Badge
                    variant="outline"
                    className="border-amber-200 bg-amber-50 px-1.5 py-0 text-[11px] font-semibold text-amber-800 tabular-nums"
                  >
                    {pendingCount}
                  </Badge>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Bottom Operator Card */}
      <div className="space-y-2 pt-4">
        <Separator />
        <div className="flex items-center gap-2.5 px-2 py-1.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-full bg-slate-100 text-slate-700">
            <User className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-semibold text-foreground">
              {operatorName}
            </p>
            <p className="text-[11px] text-muted-foreground">Operator</p>
          </div>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={handleSignOut}
          className="w-full justify-start text-xs text-muted-foreground hover:text-foreground"
        >
          <LogOut className="mr-2 h-3.5 w-3.5" />
          Sign Out
        </Button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-background">
      {/* Desktop Sidebar */}
      <aside className="hidden w-60 shrink-0 border-r border-border bg-sidebar md:block">
        <div className="sticky top-0 h-screen">{sidebarContent}</div>
      </aside>

      {/* Mobile Sidebar Overlay */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-slate-900/30"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside className="relative z-10 w-64 border-r border-border bg-sidebar">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Header */}
        <header className="sticky top-0 z-20 border-b border-border bg-card/95 backdrop-blur-xs">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
            <div className="flex items-center gap-3">
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-8 w-8 md:hidden"
                onClick={() => setMobileNavOpen(true)}
                aria-label="Open navigation"
              >
                <Menu className="h-4 w-4" />
              </Button>
              <div>
                <h1 className="text-base font-semibold tracking-tight text-foreground sm:text-lg">
                  {activeMeta.title}
                </h1>
                <p className="text-xs text-muted-foreground">
                  {activeMeta.description}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={isRefreshing}
                onClick={() => {
                  loadDashboard(token);
                  checkHealth();
                }}
                className="h-8 bg-card text-xs"
              >
                <RefreshCw
                  className={`mr-1.5 h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
                />
                Refresh
              </Button>

              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={isDraining}
                onClick={handleDrain}
                className="h-8 border-emerald-200 bg-emerald-50/70 text-xs font-medium text-emerald-800 hover:bg-emerald-100"
              >
                <Play className="mr-1.5 h-3.5 w-3.5" />
                {isDraining ? "Draining..." : "Drain Queue"}
              </Button>
            </div>
          </div>
        </header>

        {/* Main Workspace */}
        <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 px-4 py-6 sm:px-6">
          {banner && (
            <Alert
              variant={banner.type === "error" ? "destructive" : "default"}
              className={
                banner.type === "error"
                  ? "border-rose-200 bg-rose-50 text-rose-800"
                  : "border-emerald-200 bg-emerald-50 text-emerald-900"
              }
            >
              <AlertDescription className="flex items-center justify-between text-xs">
                <span>{banner.text}</span>
                <button
                  type="button"
                  onClick={() => setBanner(null)}
                  className="ml-4 font-medium underline underline-offset-2"
                >
                  Dismiss
                </button>
              </AlertDescription>
            </Alert>
          )}

          <KpiStrip metrics={metrics} pendingCount={pendingCount} />

          {activeTab === "hitl" && (
            <HitlQueueView items={hitlItems} onDecision={handleDecision} />
          )}

          {activeTab === "shadow" && (
            <ShadowEvalsView runs={shadowRuns} metrics={metrics} />
          )}

          {activeTab === "audit" && <AuditLogsView logs={auditLogs} />}

          {activeTab === "kb" && <KnowledgeBaseView token={token} />}
        </main>
      </div>
    </div>
  );
}
