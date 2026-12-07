"use client";

import { Activity, Clock, Database, DollarSign, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import type { ControlPlaneMetrics } from "@/lib/api";

interface KpiStripProps {
  metrics: ControlPlaneMetrics | null;
  pendingCount: number;
}

export function KpiStrip({ metrics, pendingCount }: KpiStripProps) {
  const statusCounts = metrics?.events_by_status ?? {};
  const totalEvents = Object.values(statusCounts).reduce((a, b) => a + b, 0);
  const completedEvents = statusCounts.completed ?? 0;
  const failedEvents = statusCounts.failed ?? 0;

  const primarySpend = metrics?.shadow_summary?.primary_cost_usd ?? 0;
  const shadowSpend = metrics?.shadow_summary?.shadow_cost_usd ?? 0;
  const totalRuns = metrics?.shadow_summary?.total_runs ?? 0;
  const avgLatency = Math.round(metrics?.shadow_summary?.avg_primary_latency_ms ?? 0);
  const avgShadowLatency = Math.round(metrics?.shadow_summary?.avg_shadow_latency_ms ?? 0);

  const hitRate = metrics?.cache_summary?.hit_rate ?? metrics?.cache_hit_rate ?? null;
  const hits = metrics?.cache_summary?.hits ?? 0;
  const totalRequests = metrics?.cache_summary?.total_requests ?? 0;

  return (
    <section
      aria-label="Key metrics"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
    >
      <Card className="border-border bg-card shadow-none">
        <CardContent className="flex items-start justify-between p-4">
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Inbound Events</p>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums text-foreground">
                {totalEvents.toLocaleString()}
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {completedEvents} done{failedEvents > 0 ? ` · ${failedEvents} failed` : ""}
              </span>
            </div>
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-emerald-50 text-emerald-700">
            <Activity className="h-4 w-4" />
          </div>
        </CardContent>
      </Card>

      <Card className="border-border bg-card shadow-none">
        <CardContent className="flex items-start justify-between p-4">
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Pending HITL</p>
            <div className="flex items-center gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums text-foreground">
                {pendingCount}
              </span>
              {pendingCount > 0 ? (
                <Badge
                  variant="outline"
                  className="border-amber-200 bg-amber-50 text-[11px] font-medium text-amber-800"
                >
                  Requires sign-off
                </Badge>
              ) : (
                <Badge
                  variant="outline"
                  className="border-emerald-200 bg-emerald-50 text-[11px] font-medium text-emerald-700"
                >
                  Queue clear
                </Badge>
              )}
            </div>
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-amber-50 text-amber-700">
            <ShieldAlert className="h-4 w-4" />
          </div>
        </CardContent>
      </Card>

      <Card className="border-border bg-card shadow-none">
        <CardContent className="flex items-start justify-between p-4">
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Primary LLM Spend</p>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums text-foreground">
                ${primarySpend.toFixed(4)}
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">
                shadow ${shadowSpend.toFixed(4)}
              </span>
            </div>
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-slate-100 text-slate-700">
            <DollarSign className="h-4 w-4" />
          </div>
        </CardContent>
      </Card>

      <Card className="border-border bg-card shadow-none">
        <CardContent className="flex items-start justify-between p-4">
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Avg Primary Latency</p>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums text-foreground">
                {avgLatency} ms
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {totalRuns > 0 ? `shadow ${avgShadowLatency} ms` : "no runs"}
              </span>
            </div>
          </div>
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-sky-50 text-sky-700">
            <Clock className="h-4 w-4" />
          </div>
        </CardContent>
      </Card>

      <Card className="border-border bg-card shadow-none">
        <CardContent className="flex items-start justify-between p-4">
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Cache Hit Rate</p>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-semibold tracking-tight tabular-nums text-foreground">
                {hitRate != null ? `${(hitRate * 100).toFixed(1)}%` : "—"}
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {totalRequests > 0 ? `${hits} hits · ${totalRequests} lookups` : "no lookups"}
              </span>
            </div>
          </div>
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-violet-50 text-violet-700">
            <Database className="h-4 w-4" />
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
