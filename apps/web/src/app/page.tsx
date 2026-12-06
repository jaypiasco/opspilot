"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Lock,
  ShieldAlert,
  Sparkles,
  XCircle,
} from "lucide-react";

function getApiBase(): string {
  const raw = (process.env.NEXT_PUBLIC_API_BASE_URL || "").trim();
  if (raw) {
    return raw.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host !== "localhost" && host !== "127.0.0.1") {
      return "/api";
    }
  }
  return "http://localhost:8000";
}

interface HitlItem {
  id: string;
  thread_id: string;
  tenant_id: string;
  tool_name: string;
  original_payload: Record<string, unknown>;
  status: string;
  approved_by?: string | null;
  created_at: string;
}

interface ShadowRun {
  id: string;
  workflow: string;
  primary_model: string;
  shadow_model: string;
  primary_latency_ms: number;
  shadow_latency_ms: number;
  primary_cost_usd: number;
  shadow_cost_usd: number;
  quality_score?: number | null;
}

interface AuditLog {
  id: string;
  event_type: string;
  actor: string;
  action: string;
  outcome: string;
  details: Record<string, unknown>;
  created_at: string;
}

export default function ControlPlanePage() {
  const [token, setToken] = useState<string>("");
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState("");
  const [activeTab, setActiveTab] = useState<"hitl" | "shadow" | "audit">("hitl");

  const [hitlItems, setHitlItems] = useState<HitlItem[]>([]);
  const [shadowRuns, setShadowRuns] = useState<ShadowRun[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [metrics, setMetrics] = useState<{
    events_by_status: Record<string, number>;
    shadow_summary: Record<string, number>;
  } | null>(null);

  const loadDashboard = useCallback(async (jwt: string) => {
    const apiBase = getApiBase();
    const headers = { Authorization: `Bearer ${jwt}` };
    const [hRes, sRes, aRes, mRes] = await Promise.all([
      fetch(`${apiBase}/admin/hitl?status_filter=all`, { headers }),
      fetch(`${apiBase}/admin/shadow-runs`, { headers }),
      fetch(`${apiBase}/admin/audit-logs`, { headers }),
      fetch(`${apiBase}/admin/metrics`, { headers }),
    ]);
    if (hRes.ok) setHitlItems((await hRes.json()).items || []);
    if (sRes.ok) setShadowRuns((await sRes.json()).items || []);
    if (aRes.ok) setAuditLogs((await aRes.json()).items || []);
    if (mRes.ok) setMetrics(await mRes.json());
  }, []);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? sessionStorage.getItem("opspilot_jwt") : null;
    if (saved) {
      setToken(saved);
      loadDashboard(saved).catch(() => {});
    }
  }, [loadDashboard]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    setAuthError("");
    const apiBase = getApiBase();
    try {
      const res = await fetch(`${apiBase}/auth/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (!res.ok) {
        setAuthError("Invalid operator credentials");
        return;
      }
      const data = await res.json();
      sessionStorage.setItem("opspilot_jwt", data.access_token);
      setToken(data.access_token);
      await loadDashboard(data.access_token);
    } catch {
      setAuthError("Cannot reach FastAPI backend at " + apiBase);
    }
  }

  async function handleDecision(id: string, decision: "approved" | "rejected") {
    if (!token) return;
    const apiBase = getApiBase();
    await fetch(`${apiBase}/admin/hitl/${id}/decision`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ decision }),
    });
    await loadDashboard(token);
  }

  const pendingCount = hitlItems.filter((i) => i.status === "pending").length;
  const totalEvents = metrics
    ? Object.values(metrics.events_by_status).reduce((a, b) => a + b, 0)
    : 0;

  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <header className="mb-8 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)] pb-5">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--accent)]" />
            <h1 className="text-xl font-semibold tracking-tight">OpsPilot Control Plane</h1>
          </div>
          <p className="mt-1 text-sm text-[var(--muted)]">
            HITL Approvals, Shadow Model Cost/Quality &amp; Security Audit
          </p>
        </div>

        {!token ? (
          <form onSubmit={handleLogin} className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="Operator"
              className="rounded-md border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-sm outline-none focus:border-[var(--accent)]"
            />
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Password"
              className="rounded-md border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-sm outline-none focus:border-[var(--accent)]"
            />
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 rounded-md bg-[var(--accent)] px-3.5 py-1.5 text-sm font-medium text-black hover:opacity-90"
            >
              <Lock className="h-3.5 w-3.5" /> Sign In
            </button>
            {authError && <span className="text-xs text-[var(--danger)]">{authError}</span>}
          </form>
        ) : (
          <button
            onClick={() => {
              sessionStorage.removeItem("opspilot_jwt");
              setToken("");
            }}
            className="rounded-md border border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted)] hover:text-[var(--text)]"
          >
            Sign Out ({username})
          </button>
        )}
      </header>

      <section className="mb-8 grid grid-cols-1 gap-4 sm:grid-cols-4">
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
          <p className="text-xs uppercase tracking-wider text-[var(--muted)]">Inbound Events</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums">{totalEvents}</p>
        </div>
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
          <p className="text-xs uppercase tracking-wider text-[var(--muted)]">Pending HITL</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--warn)]">
            {pendingCount}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
          <p className="text-xs uppercase tracking-wider text-[var(--muted)]">Primary Spend</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--accent)]">
            ${(metrics?.shadow_summary?.primary_cost_usd ?? 0).toFixed(4)}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
          <p className="text-xs uppercase tracking-wider text-[var(--muted)]">Avg Latency</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums">
            {Math.round(metrics?.shadow_summary?.avg_primary_latency_ms ?? 0)} ms
          </p>
        </div>
      </section>

      <nav className="mb-6 flex gap-2 border-b border-[var(--border)] pb-3">
        {[
          { id: "hitl", label: "HITL Queue", icon: Activity },
          { id: "shadow", label: "Shadow Model Comparison", icon: Sparkles },
          { id: "audit", label: "Security & Audit Log", icon: ShieldAlert },
        ].map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => setActiveTab(id as "hitl" | "shadow" | "audit")}
            className={`inline-flex items-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition ${
              activeTab === id
                ? "bg-[var(--surface)] text-[var(--accent)] border border-[var(--border)]"
                : "text-[var(--muted)] hover:text-[var(--text)]"
            }`}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </nav>

      {activeTab === "hitl" && (
        <div className="space-y-3">
          {hitlItems.length === 0 ? (
            <p className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-6 text-sm text-[var(--muted)]">
              {token
                ? "No HITL approvals queued."
                : "Sign in as an operator to inspect and approve interrupted LangGraph actions."}
            </p>
          ) : (
            hitlItems.map((item) => (
              <div
                key={item.id}
                className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="font-mono text-sm font-semibold text-[var(--accent)]">
                      {item.tool_name}
                    </span>
                    <span className="ml-3 text-xs text-[var(--muted)]">
                      tenant: {item.tenant_id} · status: {item.status}
                      {item.approved_by ? ` · by ${item.approved_by}` : ""}
                    </span>
                  </div>
                  {item.status === "pending" && (
                    <div className="flex gap-2">
                      <button
                        onClick={() => handleDecision(item.id, "approved")}
                        className="inline-flex items-center gap-1 rounded bg-[var(--accent)] px-3 py-1 text-xs font-semibold text-black hover:opacity-90"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" /> Approve
                      </button>
                      <button
                        onClick={() => handleDecision(item.id, "rejected")}
                        className="inline-flex items-center gap-1 rounded border border-[var(--danger)] px-3 py-1 text-xs font-semibold text-[var(--danger)] hover:bg-red-950/30"
                      >
                        <XCircle className="h-3.5 w-3.5" /> Reject
                      </button>
                    </div>
                  )}
                </div>
                <pre className="mt-3 overflow-x-auto rounded bg-black/40 p-3 font-mono text-xs text-[var(--muted)]">
                  {JSON.stringify(item.original_payload, null, 2)}
                </pre>
              </div>
            ))
          )}
        </div>
      )}

      {activeTab === "shadow" && (
        <div className="overflow-x-auto rounded-lg border border-[var(--border)] bg-[var(--surface)]">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-[var(--border)] text-xs uppercase text-[var(--muted)]">
              <tr>
                <th className="px-4 py-3">Workflow</th>
                <th className="px-4 py-3">Primary</th>
                <th className="px-4 py-3">Shadow</th>
                <th className="px-4 py-3">Latency (ms)</th>
                <th className="px-4 py-3">Cost (USD)</th>
              </tr>
            </thead>
            <tbody>
              {shadowRuns.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-[var(--muted)]">
                    No shadow evaluation runs recorded yet.
                  </td>
                </tr>
              ) : (
                shadowRuns.map((r) => (
                  <tr key={r.id} className="border-b border-[var(--border)] last:border-0">
                    <td className="px-4 py-3 font-medium">{r.workflow}</td>
                    <td className="px-4 py-3 font-mono text-xs">{r.primary_model}</td>
                    <td className="px-4 py-3 font-mono text-xs">{r.shadow_model}</td>
                    <td className="px-4 py-3 tabular-nums">
                      {r.primary_latency_ms} vs {r.shadow_latency_ms}
                    </td>
                    <td className="px-4 py-3 tabular-nums">
                      ${r.primary_cost_usd.toFixed(5)} vs ${r.shadow_cost_usd.toFixed(5)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {activeTab === "audit" && (
        <div className="space-y-2">
          {auditLogs.length === 0 ? (
            <p className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-6 text-sm text-[var(--muted)]">
              No security or audit events recorded yet.
            </p>
          ) : (
            auditLogs.map((log) => (
              <div
                key={log.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-sm"
              >
                <div>
                  <span className="font-mono text-xs text-[var(--accent)]">{log.event_type}</span>
                  <span className="mx-2 text-[var(--muted)]">·</span>
                  <span>{log.action}</span>
                  <span className="ml-2 text-xs text-[var(--muted)]">by {log.actor}</span>
                </div>
                <span className="rounded border border-[var(--border)] px-2 py-0.5 font-mono text-xs">
                  {log.outcome}
                </span>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
