export function getApiBase(): string {
  const raw = (process.env.NEXT_PUBLIC_API_BASE_URL || "").trim();
  if (raw) {
    return raw.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host !== "localhost" && host !== "127.0.0.1") {
      return "";
    }
  }
  return "http://localhost:8000";
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export interface HitlItem {
  id: string;
  thread_id: string;
  tenant_id: string;
  tool_name: string;
  original_payload: Record<string, unknown>;
  edited_payload?: Record<string, unknown> | null;
  status: "pending" | "approved" | "rejected" | string;
  approved_by?: string | null;
  approved_at?: string | null;
  decision_reason?: string | null;
  created_at: string;
}

export interface ShadowRun {
  id: string;
  workflow: string;
  primary_model: string;
  shadow_model: string;
  primary_latency_ms: number;
  shadow_latency_ms: number;
  primary_cost_usd: number;
  shadow_cost_usd: number;
  quality_score?: number | null;
  created_at?: string;
}

export interface AuditLog {
  id: string;
  tenant_id?: string;
  event_type: string;
  actor: string;
  resource?: string;
  action: string;
  outcome: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface TenantBudget {
  tenant_id: string;
  monthly_budget_usd?: number;
  current_spend_usd?: number;
  [key: string]: unknown;
}

export interface ControlPlaneMetrics {
  events_by_status: Record<string, number>;
  shadow_summary: {
    total_runs?: number;
    primary_cost_usd?: number;
    shadow_cost_usd?: number;
    avg_primary_latency_ms?: number;
    avg_shadow_latency_ms?: number;
  };
  tenant_budgets?: TenantBudget[];
  cache_summary?: {
    hit_rate?: number | null;
    hits?: number;
    misses?: number;
    total_requests?: number;
  };
  cache_hit_rate?: number | null;
}

export interface HealthStatus {
  status: string;
  database: "connected" | "unreachable" | string;
}

export interface RetrievedChunk {
  chunk_id: string;
  document_id: string;
  doc_key: string;
  title: string;
  content: string;
  rrf_score: number;
  metadata: Record<string, unknown>;
}

export interface IngestResult {
  document_id: string;
  doc_key: string;
  version: number;
  chunks_created: number;
  skipped_unchanged: boolean;
}

export interface DrainResult {
  processed?: number;
  succeeded?: number;
  failed?: number;
  [key: string]: unknown;
}

async function parseErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") return data.detail;
  } catch {
    // ignore JSON parse failure
  }
  return fallback;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${getApiBase()}/health`, { cache: "no-store" });
  if (!res.ok) {
    throw new ApiError("Health check failed", res.status);
  }
  return res.json();
}

export async function loginOperator(
  username: string,
  password: string
): Promise<{ access_token: string; username: string }> {
  const res = await fetch(`${getApiBase()}/auth/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Invalid local operator credentials"),
      res.status
    );
  }
  return res.json();
}

export async function fetchDashboardData(jwt: string): Promise<{
  hitlItems: HitlItem[];
  shadowRuns: ShadowRun[];
  auditLogs: AuditLog[];
  metrics: ControlPlaneMetrics | null;
}> {
  const apiBase = getApiBase();
  const headers = { Authorization: `Bearer ${jwt}` };

  const [hRes, sRes, aRes, mRes] = await Promise.all([
    fetch(`${apiBase}/admin/hitl?status_filter=all`, { headers, cache: "no-store" }),
    fetch(`${apiBase}/admin/shadow-runs`, { headers, cache: "no-store" }),
    fetch(`${apiBase}/admin/audit-logs`, { headers, cache: "no-store" }),
    fetch(`${apiBase}/admin/metrics`, { headers, cache: "no-store" }),
  ]);

  if (hRes.status === 401 || sRes.status === 401 || aRes.status === 401 || mRes.status === 401) {
    throw new ApiError("Session expired. Please sign in again.", 401);
  }

  const [hitlData, shadowData, auditData, metricsData] = await Promise.all([
    hRes.ok ? hRes.json() : { items: [] },
    sRes.ok ? sRes.json() : { items: [] },
    aRes.ok ? aRes.json() : { items: [] },
    mRes.ok ? mRes.json() : null,
  ]);

  return {
    hitlItems: hitlData.items || [],
    shadowRuns: shadowData.items || [],
    auditLogs: auditData.items || [],
    metrics: metricsData,
  };
}

export async function submitHitlDecision(
  jwt: string,
  id: string,
  payload: {
    decision: "approved" | "rejected";
    edited_payload?: Record<string, unknown>;
    reason?: string;
  }
): Promise<void> {
  const res = await fetch(`${getApiBase()}/admin/hitl/${id}/decision`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${jwt}`,
    },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Failed to submit HITL decision"),
      res.status
    );
  }
}

export async function drainQueue(jwt: string): Promise<DrainResult> {
  const res = await fetch(`${getApiBase()}/admin/drain`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${jwt}`,
    },
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Failed to drain pending queue"),
      res.status
    );
  }
  return res.json();
}

export interface KnowledgeDocument {
  id: string;
  tenant_id: string;
  doc_key: string;
  title: string;
  doc_type: string;
  role_scope: string[];
  source_uri: string | null;
  version: number;
  created_at: string;
  chunk_count: number;
}

export async function listKnowledgeDocuments(
  jwt: string,
  tenantId?: string
): Promise<KnowledgeDocument[]> {
  const params = tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : "";
  const res = await fetch(`${getApiBase()}/kb/documents${params}`, {
    headers: { Authorization: `Bearer ${jwt}` },
    cache: "no-store",
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Failed to load knowledge documents"),
      res.status
    );
  }
  const data = await res.json();
  return data.items || [];
}

export async function searchKnowledgeBase(body: {
  tenant_id: string;
  query: string;
  role_scopes: string[];
  top_k: number;
}): Promise<RetrievedChunk[]> {
  const res = await fetch(`${getApiBase()}/kb/search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Knowledge base search failed"),
      res.status
    );
  }
  const data = await res.json();
  return data.results || [];
}

export async function ingestKnowledgeText(
  jwt: string,
  body: {
    tenant_id: string;
    doc_key: string;
    title: string;
    content: string;
    doc_type: string;
    role_scope: string[];
  }
): Promise<IngestResult> {
  const res = await fetch(`${getApiBase()}/kb/ingest`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${jwt}`,
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "Document ingestion failed"),
      res.status
    );
  }
  return res.json();
}

export async function ingestKnowledgePdf(
  jwt: string,
  formData: FormData
): Promise<IngestResult> {
  const res = await fetch(`${getApiBase()}/kb/ingest/pdf`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${jwt}`,
    },
    body: formData,
  });
  if (!res.ok) {
    throw new ApiError(
      await parseErrorDetail(res, "PDF ingestion failed"),
      res.status
    );
  }
  return res.json();
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
  if (diffSec < 60) return `${Math.max(diffSec, 0)}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
