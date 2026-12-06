"use client";

import { useMemo, useState } from "react";
import { Search, ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatRelativeTime, type AuditLog } from "@/lib/api";

interface AuditLogsViewProps {
  logs: AuditLog[];
}

function outcomeBadge(outcome: string) {
  const norm = outcome.toLowerCase();
  if (["approved", "allowed", "success", "ok", "completed"].includes(norm)) {
    return (
      <Badge
        variant="outline"
        className="border-emerald-200 bg-emerald-50 font-mono text-[11px] text-emerald-700"
      >
        {outcome}
      </Badge>
    );
  }
  if (["rejected", "blocked", "denied", "failed", "error"].includes(norm)) {
    return (
      <Badge
        variant="outline"
        className="border-rose-200 bg-rose-50 font-mono text-[11px] text-rose-700"
      >
        {outcome}
      </Badge>
    );
  }
  return (
    <Badge variant="outline" className="font-mono text-[11px]">
      {outcome}
    </Badge>
  );
}

export function AuditLogsView({ logs }: AuditLogsViewProps) {
  const [query, setQuery] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const outcomes = useMemo(() => {
    const set = new Set(logs.map((l) => l.outcome).filter(Boolean));
    return Array.from(set).sort();
  }, [logs]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return logs.filter((log) => {
      if (outcomeFilter !== "all" && log.outcome !== outcomeFilter) return false;
      if (!q) return true;
      return (
        log.event_type.toLowerCase().includes(q) ||
        log.action.toLowerCase().includes(q) ||
        log.actor.toLowerCase().includes(q) ||
        (log.resource ?? "").toLowerCase().includes(q)
      );
    });
  }, [logs, query, outcomeFilter]);

  const selectedLog = useMemo(() => {
    if (filtered.length === 0) return null;
    return filtered.find((l) => l.id === selectedId) ?? filtered[0];
  }, [filtered, selectedId]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          Showing <strong className="text-foreground">{filtered.length}</strong> of{" "}
          {logs.length} security &amp; operator audit events
        </p>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search actor, event, action..."
              className="h-8 bg-card pl-8 text-xs"
            />
          </div>

          <Select value={outcomeFilter} onValueChange={(v) => setOutcomeFilter(v ?? "all")}>
            <SelectTrigger className="h-8 w-36 bg-card text-xs">
              <SelectValue placeholder="All Outcomes" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Outcomes</SelectItem>
              {outcomes.map((o) => (
                <SelectItem key={o} value={o}>
                  {o}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {filtered.length === 0 ? (
        <Card className="border-border bg-card shadow-none">
          <CardContent className="flex flex-col items-center justify-center py-14 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-slate-100 text-slate-600">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-foreground">
              No audit events recorded
            </p>
            <p className="mt-1 max-w-sm text-xs text-muted-foreground">
              Security gate blocks, PII masking events, and HITL operator decisions are logged here.
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <Card className="border-border bg-card shadow-none lg:col-span-8">
            <Table>
              <TableHeader>
                <TableRow className="bg-slate-50/80 hover:bg-slate-50/80">
                  <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Event Type
                  </TableHead>
                  <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Action
                  </TableHead>
                  <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Actor
                  </TableHead>
                  <TableHead className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Time
                  </TableHead>
                  <TableHead className="text-right text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Outcome
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((log) => {
                  const isSelected = selectedLog?.id === log.id;
                  return (
                    <TableRow
                      key={log.id}
                      onClick={() => setSelectedId(log.id)}
                      className={`cursor-pointer transition-colors ${
                        isSelected
                          ? "bg-emerald-50/60 hover:bg-emerald-50/80"
                          : "hover:bg-slate-50"
                      }`}
                    >
                      <TableCell className="py-3 font-mono text-xs font-medium text-foreground">
                        {log.event_type}
                      </TableCell>
                      <TableCell className="py-3 text-xs text-slate-700">
                        {log.action}
                      </TableCell>
                      <TableCell className="py-3 text-xs text-muted-foreground">
                        {log.actor}
                      </TableCell>
                      <TableCell className="py-3 text-xs text-muted-foreground tabular-nums">
                        {formatRelativeTime(log.created_at)}
                      </TableCell>
                      <TableCell className="py-3 text-right">
                        {outcomeBadge(log.outcome)}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Card>

          {selectedLog && (
            <Card className="border-border bg-card shadow-none lg:col-span-4 lg:sticky lg:top-6 lg:self-start">
              <CardHeader className="border-b border-border pb-3">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="font-mono text-sm font-semibold">
                    {selectedLog.event_type}
                  </CardTitle>
                  {outcomeBadge(selectedLog.outcome)}
                </div>
                <p className="text-xs text-muted-foreground">
                  Actor: <span className="text-foreground">{selectedLog.actor}</span>
                  {selectedLog.tenant_id ? ` · Tenant: ${selectedLog.tenant_id}` : ""}
                </p>
              </CardHeader>
              <CardContent className="space-y-3 pt-4">
                {selectedLog.resource && (
                  <div className="text-xs">
                    <span className="font-medium text-muted-foreground">Resource: </span>
                    <code className="font-mono text-foreground">{selectedLog.resource}</code>
                  </div>
                )}
                <div className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">
                    Event Details
                  </span>
                  <ScrollArea className="max-h-72 rounded-md border border-border bg-slate-50">
                    <pre className="p-3 font-mono text-xs leading-relaxed text-slate-800">
                      {JSON.stringify(selectedLog.details ?? {}, null, 2)}
                    </pre>
                  </ScrollArea>
                </div>
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
