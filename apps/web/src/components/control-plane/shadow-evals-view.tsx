"use client";

import { useMemo, useState } from "react";
import { Search, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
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

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return runs;
    return runs.filter(
      (r) =>
        r.workflow.toLowerCase().includes(q) ||
        r.primary_model.toLowerCase().includes(q) ||
        r.shadow_model.toLowerCase().includes(q)
    );
  }, [runs, query]);

  const primaryCost = metrics?.shadow_summary?.primary_cost_usd ?? 0;
  const shadowCost = metrics?.shadow_summary?.shadow_cost_usd ?? 0;
  const avgPrimaryLatency = Math.round(
    metrics?.shadow_summary?.avg_primary_latency_ms ?? 0
  );
  const avgShadowLatency = Math.round(
    metrics?.shadow_summary?.avg_shadow_latency_ms ?? 0
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <span className="rounded-md border border-border bg-card px-2.5 py-1.5 tabular-nums">
            Runs: <strong className="text-foreground">{runs.length}</strong>
          </span>
          <span className="rounded-md border border-border bg-card px-2.5 py-1.5 tabular-nums">
            Total Cost:{" "}
            <strong className="text-foreground">${primaryCost.toFixed(4)}</strong>{" "}
            vs shadow{" "}
            <strong className="text-emerald-700">${shadowCost.toFixed(4)}</strong>
          </span>
          <span className="rounded-md border border-border bg-card px-2.5 py-1.5 tabular-nums">
            Avg Latency:{" "}
            <strong className="text-foreground">{avgPrimaryLatency} ms</strong> vs{" "}
            <strong className="text-sky-700">{avgShadowLatency} ms</strong>
          </span>
        </div>

        <div className="relative w-64">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter workflow or model..."
            className="h-8 bg-card pl-8 text-xs"
          />
        </div>
      </div>

      {filtered.length === 0 ? (
        <Card className="border-border bg-card shadow-none">
          <CardContent className="flex flex-col items-center justify-center py-14 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-slate-100 text-slate-600">
              <Sparkles className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-foreground">
              No shadow evaluation runs
            </p>
            <p className="mt-1 max-w-sm text-xs text-muted-foreground">
              Shadow model A/B comparisons for cost, latency, and quality will appear here once workflows execute.
            </p>
          </CardContent>
        </Card>
      ) : (
        <Card className="border-border bg-card shadow-none">
          <Table>
            <TableHeader>
              <TableRow className="bg-slate-50/80 hover:bg-slate-50/80">
                <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Workflow
                </TableHead>
                <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Primary Model
                </TableHead>
                <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Shadow Model
                </TableHead>
                <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Latency (Primary vs Shadow)
                </TableHead>
                <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Cost (USD)
                </TableHead>
                <TableHead className="text-right text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Quality
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((r) => {
                const latencyDelta = r.shadow_latency_ms - r.primary_latency_ms;
                const costDelta = r.shadow_cost_usd - r.primary_cost_usd;
                return (
                  <TableRow key={r.id} className="hover:bg-slate-50">
                    <TableCell className="py-3 font-medium text-foreground">
                      {r.workflow}
                    </TableCell>
                    <TableCell className="py-3 font-mono text-xs text-slate-700">
                      {r.primary_model}
                    </TableCell>
                    <TableCell className="py-3 font-mono text-xs text-slate-700">
                      {r.shadow_model}
                    </TableCell>
                    <TableCell className="py-3 text-xs tabular-nums">
                      <span className="font-medium text-foreground">
                        {r.primary_latency_ms} ms
                      </span>{" "}
                      <span className="text-muted-foreground">
                        vs {r.shadow_latency_ms} ms
                      </span>
                      <span
                        className={`ml-1.5 text-[11px] ${
                          latencyDelta <= 0 ? "text-emerald-700" : "text-amber-700"
                        }`}
                      >
                        ({latencyDelta > 0 ? `+${latencyDelta}` : latencyDelta} ms)
                      </span>
                    </TableCell>
                    <TableCell className="py-3 text-xs tabular-nums">
                      <span className="font-medium text-foreground">
                        ${r.primary_cost_usd.toFixed(5)}
                      </span>{" "}
                      <span className="text-muted-foreground">
                        vs ${r.shadow_cost_usd.toFixed(5)}
                      </span>
                      <span
                        className={`ml-1.5 text-[11px] ${
                          costDelta <= 0 ? "text-emerald-700" : "text-rose-700"
                        }`}
                      >
                        ({costDelta > 0 ? "+" : ""}
                        {costDelta.toFixed(5)})
                      </span>
                    </TableCell>
                    <TableCell className="py-3 text-right tabular-nums">
                      {r.quality_score != null ? (
                        <Badge
                          variant="outline"
                          className={
                            r.quality_score >= 0.8
                              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                              : r.quality_score >= 0.5
                                ? "border-amber-200 bg-amber-50 text-amber-800"
                                : "border-rose-200 bg-rose-50 text-rose-700"
                          }
                        >
                          {(r.quality_score * 100).toFixed(0)}%
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      )}
    </div>
  );
}
