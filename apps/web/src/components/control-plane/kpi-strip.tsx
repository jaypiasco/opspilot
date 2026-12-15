"use client";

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
  const avgLatency = Math.round(
    metrics?.shadow_summary?.avg_primary_latency_ms ?? 0
  );
  const avgShadowLatency = Math.round(
    metrics?.shadow_summary?.avg_shadow_latency_ms ?? 0
  );

  const hitRate =
    metrics?.cache_summary?.hit_rate ?? metrics?.cache_hit_rate ?? null;
  const hits = metrics?.cache_summary?.hits ?? 0;
  const totalRequests = metrics?.cache_summary?.total_requests ?? 0;

  return (
    <section
      aria-label="Key metrics"
      className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
    >
      <Card className="rounded-md border border-border bg-card py-0 shadow-none">
        <CardContent className="space-y-2 p-4">
          <p className="micro-label text-muted-foreground">Inbound Events</p>
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-2xl font-medium tracking-tight tabular-nums text-foreground">
              {totalEvents.toLocaleString()}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {completedEvents} done
              {failedEvents > 0 ? ` · ${failedEvents} failed` : ""}
            </span>
          </div>
        </CardContent>
      </Card>

      <Card className="rounded-md border border-border bg-card py-0 shadow-none">
        <CardContent className="space-y-2 p-4">
          <div className="flex items-center justify-between gap-2">
            <p className="micro-label text-muted-foreground">Pending HITL</p>
            {pendingCount > 0 ? (
              <Badge
                variant="outline"
                className="rounded-sm border-[#e6c9a2] bg-[#fdf6ec] font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-[#b45309]"
              >
                Sign-off
              </Badge>
            ) : (
              <Badge
                variant="outline"
                className="rounded-sm border-[#c5d9cd] bg-[#ebf2ee] font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-[#2b5b45]"
              >
                Clear
              </Badge>
            )}
          </div>
          <span className="block text-2xl font-medium tracking-tight tabular-nums text-foreground">
            {pendingCount}
          </span>
        </CardContent>
      </Card>

      <Card className="rounded-md border border-border bg-card py-0 shadow-none">
        <CardContent className="space-y-2 p-4">
          <p className="micro-label text-muted-foreground">Primary LLM Spend</p>
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-2xl font-medium tracking-tight tabular-nums text-foreground">
              ${primarySpend.toFixed(4)}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              shadow ${shadowSpend.toFixed(4)}
            </span>
          </div>
        </CardContent>
      </Card>

      <Card className="rounded-md border border-border bg-card py-0 shadow-none">
        <CardContent className="space-y-2 p-4">
          <p className="micro-label text-muted-foreground">
            Avg Primary Latency
          </p>
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-2xl font-medium tracking-tight tabular-nums text-foreground">
              {avgLatency} ms
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {totalRuns > 0 ? `shadow ${avgShadowLatency} ms` : "no runs"}
            </span>
          </div>
        </CardContent>
      </Card>

      <Card className="rounded-md border border-border bg-card py-0 shadow-none">
        <CardContent className="space-y-2 p-4">
          <p className="micro-label text-muted-foreground">Cache Hit Rate</p>
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-2xl font-medium tracking-tight tabular-nums text-foreground">
              {hitRate != null ? `${(hitRate * 100).toFixed(1)}%` : "—"}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {totalRequests > 0
                ? `${hits} hits · ${totalRequests} lookups`
                : "no lookups"}
            </span>
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
