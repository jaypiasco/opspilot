"use client";

import { useMemo, useState } from "react";
import {
  Check,
  CheckCircle2,
  Copy,
  FilePenLine,
  Search,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
import { Textarea } from "@/components/ui/textarea";
import { formatRelativeTime, type HitlItem } from "@/lib/api";

interface HitlQueueViewProps {
  items: HitlItem[];
  onDecision: (
    id: string,
    payload: {
      decision: "approved" | "rejected";
      edited_payload?: Record<string, unknown>;
      reason?: string;
    }
  ) => Promise<void>;
}

type StatusFilter = "pending" | "approved" | "rejected" | "all";

function stripUntrustedSignalTags(value: string): string {
  return value
    .replace(/<\/?untrusted_signal[^>]*>/gi, "")
    .replace(/\r\n/g, "\n")
    .trim();
}

function normalizeToolPayload(
  payload: Record<string, unknown>,
  toolName?: string
): Record<string, unknown> {
  const normalized: Record<string, unknown> = { ...payload };

  if (toolName === "draft_cms_post" && typeof normalized.title === "string") {
    const title = stripUntrustedSignalTags(normalized.title);
    const firstBodyLine =
      typeof normalized.markdown_body === "string"
        ? normalized.markdown_body.split(/\r?\n/).find((line) => line.trim())
        : undefined;
    normalized.title =
      title ||
      (firstBodyLine
        ? stripUntrustedSignalTags(firstBodyLine)
            .replace(/^#{1,6}\s*/, "")
            .replace(/^\*{1,2}(.*?)\*{1,2}$/, "$1")
            .trim()
        : "") ||
      "OpsPilot CMS Draft";
  }

  if (typeof normalized.summary === "string") {
    normalized.summary = stripUntrustedSignalTags(normalized.summary);
  }

  if (typeof normalized.description === "string") {
    normalized.description = stripUntrustedSignalTags(normalized.description);
  }

  if (!normalized.issue_type && normalized.project) {
    normalized.issue_type = "Incident";
  }

  if (!normalized.customer_email) {
    const candidate =
      typeof normalized.reporter_email === "string"
        ? normalized.reporter_email
        : typeof normalized.email === "string"
          ? normalized.email
          : null;
    if (candidate) {
      normalized.customer_email = candidate;
    }
  }

  return normalized;
}

function statusBadge(status: string) {
  switch (status) {
    case "pending":
      return (
        <Badge
          variant="outline"
          className="rounded-sm border-[#e6c9a2] bg-[#fdf6ec] font-mono text-[10px] uppercase tracking-[0.08em] text-[#b45309]"
        >
          Pending
        </Badge>
      );
    case "approved":
      return (
        <Badge
          variant="outline"
          className="rounded-sm border-[#c5d9cd] bg-[#ebf2ee] font-mono text-[10px] uppercase tracking-[0.08em] text-[#2b5b45]"
        >
          Approved
        </Badge>
      );
    case "rejected":
      return (
        <Badge
          variant="outline"
          className="rounded-sm border-[#e8b4b4] bg-[#fdf2f2] font-mono text-[10px] uppercase tracking-[0.08em] text-[#ba1a1a]"
        >
          Rejected
        </Badge>
      );
    default:
      return (
        <Badge variant="outline" className="capitalize">
          {status}
        </Badge>
      );
  }
}

export function HitlQueueView({ items, onDecision }: HitlQueueViewProps) {
  const [statusFilter, setStatusFilter] = useState<StatusFilter | null>(null);
  const [tenantFilter, setTenantFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [submittingId, setSubmittingId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string>("");

  // Edit & Approve modal state
  const [editItem, setEditItem] = useState<HitlItem | null>(null);
  const [editJson, setEditJson] = useState<string>("");
  const [editReason, setEditReason] = useState<string>("");
  const [jsonError, setJsonError] = useState<string>("");

  // Reject modal state
  const [rejectItem, setRejectItem] = useState<HitlItem | null>(null);
  const [rejectReason, setRejectReason] = useState<string>("");

  const tenants = useMemo(() => {
    const set = new Set(items.map((i) => i.tenant_id).filter(Boolean));
    return Array.from(set).sort();
  }, [items]);

  const counts = useMemo(() => {
    return {
      pending: items.filter((i) => i.status === "pending").length,
      approved: items.filter((i) => i.status === "approved").length,
      rejected: items.filter((i) => i.status === "rejected").length,
      all: items.length,
    };
  }, [items]);

  const effectiveStatusFilter: StatusFilter =
    statusFilter ?? (counts.pending > 0 || items.length === 0 ? "pending" : "all");

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return items.filter((item) => {
      if (effectiveStatusFilter !== "all" && item.status !== effectiveStatusFilter) {
        return false;
      }
      if (tenantFilter !== "all" && item.tenant_id !== tenantFilter) return false;
      if (!q) return true;
      return (
        item.tool_name.toLowerCase().includes(q) ||
        item.thread_id.toLowerCase().includes(q) ||
        item.tenant_id.toLowerCase().includes(q) ||
        JSON.stringify(item.original_payload).toLowerCase().includes(q)
      );
    });
  }, [items, effectiveStatusFilter, tenantFilter, searchQuery]);

  const selectedItem = useMemo(() => {
    if (filteredItems.length === 0) return null;
    return filteredItems.find((i) => i.id === selectedId) ?? filteredItems[0];
  }, [filteredItems, selectedId]);

  async function handleCopyPayload(item: HitlItem) {
    const payload =
      item.edited_payload ?? normalizeToolPayload(item.original_payload, item.tool_name);
    try {
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
      setCopiedId(item.id);
      setTimeout(() => setCopiedId((prev) => (prev === item.id ? null : prev)), 1800);
    } catch {
      // clipboard unavailable
    }
  }

  async function handleQuickApprove(item: HitlItem) {
    setActionError("");
    setSubmittingId(item.id);
    try {
      await onDecision(item.id, { decision: "approved" });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to approve item");
    } finally {
      setSubmittingId(null);
    }
  }

  function openEditDialog(item: HitlItem) {
    setEditItem(item);
    setEditJson(
      JSON.stringify(
        item.edited_payload ?? normalizeToolPayload(item.original_payload, item.tool_name),
        null,
        2
      )
    );
    setEditReason("");
    setJsonError("");
  }

  async function handleConfirmEditApprove(e: React.FormEvent) {
    e.preventDefault();
    if (!editItem) return;
    let parsed: Record<string, unknown>;
    try {
      const val = JSON.parse(editJson);
      if (!val || typeof val !== "object" || Array.isArray(val)) {
        setJsonError("Payload must be a JSON object.");
        return;
      }
      parsed = val as Record<string, unknown>;
    } catch {
      setJsonError("Invalid JSON syntax. Please fix before approving.");
      return;
    }

    setActionError("");
    setSubmittingId(editItem.id);
    try {
      await onDecision(editItem.id, {
        decision: "approved",
        edited_payload: parsed,
        reason: editReason.trim() || undefined,
      });
      setEditItem(null);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to submit edited approval");
    } finally {
      setSubmittingId(null);
    }
  }

  async function handleConfirmReject(e: React.FormEvent) {
    e.preventDefault();
    if (!rejectItem) return;
    setActionError("");
    setSubmittingId(rejectItem.id);
    try {
      await onDecision(rejectItem.id, {
        decision: "rejected",
        reason: rejectReason.trim() || undefined,
      });
      setRejectItem(null);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to reject item");
    } finally {
      setSubmittingId(null);
    }
  }

  return (
    <div className="space-y-4">
      {/* Filter Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Status filter">
          {(
            [
              { id: "pending", label: "Pending", count: counts.pending },
              { id: "approved", label: "Approved", count: counts.approved },
              { id: "rejected", label: "Rejected", count: counts.rejected },
              { id: "all", label: "All", count: counts.all },
            ] as const
          ).map((tab) => {
            const active = effectiveStatusFilter === tab.id;
            return (
              <Button
                key={tab.id}
                type="button"
                size="sm"
                variant={active ? "default" : "outline"}
                onClick={() => setStatusFilter(tab.id)}
                className={
                  active
                    ? "h-8 text-xs font-medium"
                    : "h-8 bg-card text-xs font-medium text-muted-foreground hover:text-foreground"
                }
              >
                {tab.label}
                <span
                  className={`ml-1.5 rounded px-1.5 py-0.5 text-[11px] tabular-nums ${
                    active
                      ? "bg-white/20 text-white"
                      : "bg-secondary text-secondary-foreground"
                  }`}
                >
                  {tab.count}
                </span>
              </Button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-56 sm:w-64">
            <Search
              className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Search HITL approvals"
              placeholder="Search tool, thread ID, payload…"
              className="h-8 bg-card pl-8 text-xs shadow-none"
            />
          </div>

          <Select value={tenantFilter} onValueChange={(v) => setTenantFilter(v ?? "all")}>
            <SelectTrigger className="h-8 w-36 bg-card text-xs">
              <SelectValue placeholder="All Tenants" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Tenants</SelectItem>
              {tenants.map((t) => (
                <SelectItem key={t} value={t}>
                  {t}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {actionError && (
        <Alert variant="destructive" className="border-rose-200 bg-rose-50 text-rose-800">
          <AlertDescription className="text-xs">{actionError}</AlertDescription>
        </Alert>
      )}

      {/* Master-Detail Split View */}
      {filteredItems.length === 0 ? (
        <Card className="border-border bg-card shadow-none">
          <CardContent className="flex flex-col items-center justify-center py-14 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-sm border border-[#c5d9cd] bg-[#ebf2ee] text-[#2b5b45]">
              <ShieldCheck className="h-5 w-5" aria-hidden="true" />
            </div>
            <p className="font-serif text-lg font-normal text-foreground">
              No matching HITL approvals
            </p>
            <p className="mt-1 max-w-sm text-xs text-muted-foreground">
              {items.length === 0
                ? "Interrupted LangGraph tool calls requiring operator sign-off will appear here."
                : "Try adjusting your status filter, tenant, or search query."}
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* Queue Table */}
          <Card className="border-border bg-card shadow-none lg:col-span-7">
            <Table>
              <TableHeader>
                <TableRow className="bg-secondary/70 hover:bg-secondary/70">
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Tool &amp; Thread ID
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Tenant
                  </TableHead>
                  <TableHead className="micro-label text-[10px] text-muted-foreground">
                    Created
                  </TableHead>
                  <TableHead className="micro-label text-right text-[10px] text-muted-foreground">
                    Status
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredItems.map((item) => {
                  const isSelected = selectedItem?.id === item.id;
                  return (
                    <TableRow
                      key={item.id}
                      onClick={() => setSelectedId(item.id)}
                      className={`cursor-pointer transition-colors ${
                        isSelected
                          ? "bg-[#ebf2ee] hover:bg-[#e1ece5]"
                          : "hover:bg-secondary/40"
                      }`}
                    >
                      <TableCell className="py-3">
                        <div className="flex items-center gap-2">
                          <span
                            className={`h-4 w-0.5 rounded-full ${
                              isSelected ? "bg-primary" : "bg-transparent"
                            }`}
                          />
                          <div>
                            <div className="font-mono text-xs font-semibold text-foreground">
                              {item.tool_name}
                            </div>
                            <div className="font-mono text-[11px] text-muted-foreground">
                              {item.thread_id}
                            </div>
                          </div>
                        </div>
                      </TableCell>
                      <TableCell className="py-3">
                        <Badge variant="secondary" className="font-normal text-xs">
                          {item.tenant_id}
                        </Badge>
                      </TableCell>
                      <TableCell className="py-3 text-xs text-muted-foreground tabular-nums">
                        {formatRelativeTime(item.created_at)}
                      </TableCell>
                      <TableCell className="py-3 text-right">
                        {statusBadge(item.status)}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Card>

          {/* Sticky Inspector Panel */}
          {selectedItem && (
            <Card className="border-border bg-card shadow-none lg:col-span-5 lg:sticky lg:top-6 lg:self-start">
              <CardHeader className="border-b border-border pb-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm font-semibold text-foreground">
                        {selectedItem.tool_name}
                      </span>
                      <Badge variant="secondary" className="text-xs font-normal">
                        {selectedItem.tenant_id}
                      </Badge>
                    </div>
                    <p className="font-mono text-xs text-muted-foreground">
                      Thread: {selectedItem.thread_id} ·{" "}
                      {formatRelativeTime(selectedItem.created_at)}
                    </p>
                  </div>
                  {statusBadge(selectedItem.status)}
                </div>
              </CardHeader>

              <CardContent className="space-y-4 pt-4">
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-muted-foreground">
                      {selectedItem.edited_payload
                        ? "Edited Tool Payload (JSON)"
                        : selectedItem.tool_name === "draft_cms_post"
                          ? "Proposed Tool Payload (draft_cms_post JSON)"
                          : "Proposed Tool Payload (JSON)"}
                    </span>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => handleCopyPayload(selectedItem)}
                      className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                    >
                      {copiedId === selectedItem.id ? (
                        <>
                          <Check className="mr-1 h-3.5 w-3.5 text-emerald-600" />
                          Copied
                        </>
                      ) : (
                        <>
                          <Copy className="mr-1 h-3.5 w-3.5" />
                          Copy
                        </>
                      )}
                    </Button>
                  </div>

                  <ScrollArea className="max-h-72 rounded-sm border border-border bg-secondary/60">
                    <pre className="p-3 font-mono text-xs leading-relaxed text-foreground">
                      {JSON.stringify(
                        selectedItem.edited_payload ??
                          normalizeToolPayload(
                            selectedItem.original_payload,
                            selectedItem.tool_name
                          ),
                        null,
                        2
                      )}
                    </pre>
                  </ScrollArea>
                </div>

                {selectedItem.status !== "pending" && (
                  <div className="space-y-1 rounded-sm border border-border bg-secondary/60 px-3 py-2.5 text-xs text-muted-foreground">
                    <div>
                      <span className="font-medium text-foreground">Decision:</span>{" "}
                      <span className="capitalize">{selectedItem.status}</span>
                      {selectedItem.approved_by ? ` by ${selectedItem.approved_by}` : ""}
                      {selectedItem.approved_at
                        ? ` (${formatRelativeTime(selectedItem.approved_at)})`
                        : ""}
                    </div>
                    {selectedItem.decision_reason && (
                      <div>
                        <span className="font-medium text-foreground">Reason:</span>{" "}
                        {selectedItem.decision_reason}
                      </div>
                    )}
                  </div>
                )}

                {selectedItem.status === "pending" && (
                  <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={submittingId === selectedItem.id}
                      onClick={() => {
                        setRejectItem(selectedItem);
                        setRejectReason("");
                      }}
                      className="border-[#e8b4b4] text-[#ba1a1a] hover:bg-[#fdf2f2] hover:text-[#93000a]"
                    >
                      <XCircle className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                      Reject
                    </Button>

                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={submittingId === selectedItem.id}
                      onClick={() => openEditDialog(selectedItem)}
                    >
                      <FilePenLine className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                      Edit &amp; Approve
                    </Button>

                    <Button
                      type="button"
                      size="sm"
                      disabled={submittingId === selectedItem.id}
                      onClick={() => handleQuickApprove(selectedItem)}
                    >
                      <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                      {submittingId === selectedItem.id ? "Approving…" : "Approve"}
                    </Button>
                  </div>
                )}
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {/* Edit & Approve Dialog */}
      <Dialog open={!!editItem} onOpenChange={(open) => !open && setEditItem(null)}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle className="text-base">Edit Payload &amp; Approve</DialogTitle>
            <DialogDescription className="text-xs">
              Modify the JSON arguments for{" "}
              <code className="font-mono font-semibold text-foreground">
                {editItem?.tool_name}
              </code>{" "}
              before resuming execution.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleConfirmEditApprove} className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="edit-payload-json">Tool Payload (JSON)</Label>
              <Textarea
                id="edit-payload-json"
                value={editJson}
                onChange={(e) => {
                  setEditJson(e.target.value);
                  setJsonError("");
                }}
                rows={10}
                className="font-mono text-xs"
              />
              {jsonError && <p className="text-xs text-rose-600">{jsonError}</p>}
            </div>
            <div className="space-y-2">
              <Label htmlFor="edit-reason">Operator Note (optional)</Label>
              <Input
                id="edit-reason"
                value={editReason}
                onChange={(e) => setEditReason(e.target.value)}
                placeholder="e.g. Scoped priority down from P0 to P1"
              />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setEditItem(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={submittingId === editItem?.id}>
                <CheckCircle2 className="mr-1.5 h-4 w-4" />
                Save &amp; Approve
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Reject Dialog */}
      <Dialog open={!!rejectItem} onOpenChange={(open) => !open && setRejectItem(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="text-base">Reject Action</DialogTitle>
            <DialogDescription className="text-xs">
              Rejecting{" "}
              <code className="font-mono font-semibold text-foreground">
                {rejectItem?.tool_name}
              </code>{" "}
              will halt this tool call and record the decision in the audit log.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleConfirmReject} className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="reject-reason">Rejection Reason (optional)</Label>
              <Textarea
                id="reject-reason"
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                rows={3}
                placeholder="e.g. Duplicate ticket or insufficient context"
              />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setRejectItem(null)}>
                Cancel
              </Button>
              <Button
                type="submit"
                variant="destructive"
                disabled={submittingId === rejectItem?.id}
              >
                <XCircle className="mr-1.5 h-4 w-4" />
                Confirm Rejection
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
