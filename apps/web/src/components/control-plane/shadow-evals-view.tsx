"use client";

import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { ControlPlaneMetrics, ShadowRun } from "@/lib/api";

interface ShadowEvalsViewProps {
  runs: ShadowRun[];
  metrics: ControlPlaneMetrics | null;
}

export function ShadowEvalsView({ runs, metrics }: ShadowEvalsViewProps) {
  const [query, setQuery] = useState("");

  const pairedRuns = useMemo(
    () => runs.filter((r) => r.shadow_latency_ms > 0),
    [runs]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return pairedRuns;
    return pairedRuns.filter(
      (r) =>
        r.workflow.toLowerCase().includes(q) ||
        r.primary_model.toLowerCase().includes(q) ||
        r.shadow_model.toLowerCase().includes(q)
    );
  }, [pairedRuns, query]);

  const primaryCost = metrics?.shadow_summary?.primary_cost_usd ?? 0;
  const shadowCost = metrics?.shadow_summary?.shadow_cost_usd ?? 0;
  const avgPrimaryLatency = Math.round(
    metrics?.shadow_summary?.avg_primary_latency_ms ?? 0
  );
  const avgShadowLatency = Math.round(
    metrics?.shadow_summary?.avg_shadow_latency_ms ?? 0
  );

  const chartRuns = useMemo(() => filtered.slice(0, 6), [filtered]);
  const maxLatency = useMemo(() => {
    if (chartRuns.length === 0) return 1000;
    return Math.max(
      ...chartRuns.flatMap((r) => [r.primary_latency_ms, r.shadow_latency_ms]),
      100
    );
  }, [chartRuns]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5 text-xs text-muted-foreground">
          <span className="rounded-sm border border-border bg-card px-2.5 py-1.5 tabular-nums">
            <span className="micro-label mr-1.5 text-[10px]">Paired Runs</span>
            <strong className="font-medium text-foreground">
              {pairedRuns.length}
            </strong>
          </span>
          <span className="rounded-sm border border-border bg-card px-2.5 py-1.5 tabular-nums">
            <span className="micro-label mr-1.5 text-[10px]">Spend</span>
            <strong className="font-medium text-foreground">
              ${primaryCost.toFixed(4)}
            </strong>{" "}
            vs shadow{" "}
            <strong className="font-medium text-primary">
              ${shadowCost.toFixed(4)}
            </strong>
          </span>
          <span className="rounded-sm border border-border bg-card px-2.5 py-1.5 tabular-nums">
            <span className="micro-label mr-1.5 text-[10px]">Avg Latency</span>
            <strong className="font-medium text-foreground">
              {avgPrimaryLatency} ms
            </strong>{" "}
            vs{" "}
            <strong className="font-medium text-[#b45309]">
              {avgShadowLatency} ms
            </strong>
          </span>
        </div>

        <div className="relative w-64">
          <Search
            className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Filter shadow evaluation runs"
            placeholder="Filter workflow or model…"
            className="h-8 bg-card pl-8 text-xs shadow-none"
          />
        </div>
      </div>

      {filtered.length === 0 ? (
        <Card className="rounded-md border border-border bg-card shadow-none">
          <CardContent className="flex flex-col items-center justify-center py-14 text-center">
            <p className="micro-label text-muted-foreground">EMPTY STATE</p>
            <p className="mt-2 font-serif text-lg font-normal text-foreground">
              No shadow evaluation runs
            </p>
            <p className="mt-1 max-w-sm text-xs text-muted-foreground">
              Shadow model A/B comparisons for cost, latency, and quality will
              appear here once workflows execute.
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {/* Organic Technical Chart Card */}
          <Card className="rounded-md border border-border bg-card py-0 shadow-none">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
              <div>
                <p className="micro-label text-muted-foreground">
                  SHADOW MODEL LATENCY COMPARISON (MS)
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  Primary vs shadow execution latency across latest{" "}
                  {chartRuns.length} run{chartRuns.length === 1 ? "" : "s"}
                </p>
              </div>
              <div className="flex items-center gap-4 font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
                <span className="flex items-center gap-1.5">
                  <span
                    className="inline-block h-2 w-2 rounded-[1px] bg-primary"
                    aria-hidden="true"
                  />
                  Primary
                </span>
                <span className="flex items-center gap-1.5">
                  <span
                    className="inline-block h-2 w-2 rounded-[1px] bg-[#b45309]"
                    aria-hidden="true"
                  />
                  Shadow
                </span>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 p-4">
              {chartRuns.map((run) => {
                const shadowRan = run.shadow_latency_ms > 0;
                const primaryPct = Math.max(
                  4,
                  Math.round((run.primary_latency_ms / maxLatency) * 100)
                );
                const shadowPct = shadowRan
                  ? Math.max(
                      4,
                      Math.round((run.shadow_latency_ms / maxLatency) * 100)
                    )
                  : 0;
                return (
                  <div key={run.id} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-medium text-foreground">
                        {run.workflow}
                      </span>
                      <span className="shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums">
                        {run.primary_latency_ms} ms /{" "}
                        {shadowRan ? `${run.shadow_latency_ms} ms` : "not run"}
                      </span>
                    </div>
                    <div className="space-y-1">
                      <div className="h-2 w-full overflow-hidden rounded-[2px] bg-secondary">
                        <div
                          className="h-full bg-primary transition-[width] duration-300"
                          style={{ width: `${primaryPct}%` }}
                        />
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-[2px] bg-secondary">
                        <div
                          className="h-full bg-[#b45309] transition-[width] duration-300"
                          style={{ width: `${shadowPct}%` }}
                        />
                      </div>
                    </div>
                  </div>
                );
              })}
            </CardContent>
          </Card>

          <Card className="rounded-md border border-border bg-card py-0 shadow-none">
            <Table>
              <TableHeader>
                <TableRow className="bg-secondary/70 hover:bg-secondary/70">
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Workflow
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Primary Model
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Shadow Model
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Latency (Primary vs Shadow)
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Cost (USD)
                  </TableHead>
                  <TableHead className="micro-label text-right text-[10px] text-muted-foreground">
                    Quality
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((r) => {
                  const shadowRan = r.shadow_latency_ms > 0;
                  const latencyDelta = r.shadow_latency_ms - r.primary_latency_ms;
                  const costDelta = r.shadow_cost_usd - r.primary_cost_usd;
                  return (
                    <TableRow key={r.id} className="hover:bg-secondary/40">
                      <TableCell className="py-3 font-medium text-foreground">
                        {r.workflow}
                      </TableCell>
                      <TableCell
                        className="py-3 font-mono text-xs text-muted-foreground"
                        translate="no"
                      >
                        {r.primary_model}
                      </TableCell>
                      <TableCell
                        className="py-3 font-mono text-xs text-muted-foreground"
                        translate="no"
                      >
                        {r.shadow_model}
                      </TableCell>
                      <TableCell className="py-3 text-xs tabular-nums">
                        <span className="font-medium text-foreground">
                          {r.primary_latency_ms} ms
                        </span>{" "}
                        {shadowRan ? (
                          <>
                            <span className="text-muted-foreground">
                              vs {r.shadow_latency_ms} ms
                            </span>
                            <span
                              className={`ml-1.5 font-mono text-[11px] ${
                                latencyDelta <= 0
                                  ? "text-[#2b5b45]"
                                  : "text-[#b45309]"
                              }`}
                            >
                              (
                              {latencyDelta > 0
                                ? `+${latencyDelta}`
                                : latencyDelta}{" "}
                              ms)
                            </span>
                          </>
                        ) : (
                          <span className="text-muted-foreground">
                            vs —{" "}
                            <span className="ml-1 font-mono text-[11px]">
                              (not run)
                            </span>
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="py-3 text-xs tabular-nums">
                        <span className="font-medium text-foreground">
                          ${r.primary_cost_usd.toFixed(5)}
                        </span>{" "}
                        {shadowRan ? (
                          <>
                            <span className="text-muted-foreground">
                              vs ${r.shadow_cost_usd.toFixed(5)}
                            </span>
                            <span
                              className={`ml-1.5 font-mono text-[11px] ${
                                costDelta <= 0
                                  ? "text-[#2b5b45]"
                                  : "text-[#b45309]"
                              }`}
                            >
                              ({costDelta > 0 ? "+" : ""}
                              {costDelta.toFixed(5)})
                            </span>
                          </>
                        ) : (
                          <span className="text-muted-foreground">vs —</span>
                        )}
                      </TableCell>
                      <TableCell className="py-3 text-right tabular-nums">
                        {r.quality_score != null ? (
                          <Badge
                            variant="outline"
                            className="rounded-sm border-[#c5d9cd] bg-[#ebf2ee] font-mono text-[11px] font-medium text-[#2b5b45]"
                          >
                            {Math.round(r.quality_score * 100)}%
                          </Badge>
                        ) : (
                          <span className="font-mono text-xs text-muted-foreground">
                            —
                          </span>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Card>
        </div>
      )}
    </div>
  );
}
