"use client";

import { useCallback, useEffect, useState } from "react";
import { FileUp, Plus, Search } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  ingestKnowledgePdf,
  ingestKnowledgeText,
  listKnowledgeDocuments,
  searchKnowledgeBase,
  type KnowledgeDocument,
  type RetrievedChunk,
} from "@/lib/api";

interface KnowledgeBaseViewProps {
  token: string;
}

export function KnowledgeBaseView({ token }: KnowledgeBaseViewProps) {
  const [query, setQuery] = useState("");
  const [tenantId, setTenantId] = useState("default");
  const [roleScopes, setRoleScopes] = useState("default");
  const [results, setResults] = useState<RetrievedChunk[]>([]);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [isLoadingDocs, setIsLoadingDocs] = useState(Boolean(token));
  const [hasSearched, setHasSearched] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState("");

  // Ingest modal state
  const [ingestOpen, setIngestOpen] = useState(false);
  const [ingestTab, setIngestTab] = useState<"text" | "pdf">("text");
  const [docKey, setDocKey] = useState("");
  const [docTitle, setDocTitle] = useState("");
  const [docType, setDocType] = useState("runbook");
  const [docTenant, setDocTenant] = useState("default");
  const [docScopes, setDocScopes] = useState("default");
  const [docContent, setDocContent] = useState("");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [isIngesting, setIsIngesting] = useState(false);
  const [ingestMessage, setIngestMessage] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const loadDocuments = useCallback(async () => {
    if (!token) return;
    try {
      const items = await listKnowledgeDocuments(token);
      setDocuments(items);
    } catch {
      // Non-fatal: search still works even if document listing fails.
    } finally {
      setIsLoadingDocs(false);
    }
  }, [token]);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    listKnowledgeDocuments(token)
      .then((items) => {
        if (!cancelled) setDocuments(items);
      })
      .catch(() => {
        // Non-fatal: search still works even if document listing fails.
      })
      .finally(() => {
        if (!cancelled) setIsLoadingDocs(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setSearchError("");
    setIsSearching(true);
    try {
      const scopes = roleScopes
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const chunks = await searchKnowledgeBase({
        tenant_id: tenantId.trim() || "default",
        query: query.trim(),
        role_scopes: scopes.length > 0 ? scopes : ["default"],
        top_k: 8,
      });
      setResults(chunks);
      setHasSearched(true);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setIsSearching(false);
    }
  }

  async function handleIngest(e: React.FormEvent) {
    e.preventDefault();
    setIngestMessage(null);
    setIsIngesting(true);

    try {
      const scopes = docScopes
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      if (ingestTab === "text") {
        const res = await ingestKnowledgeText(token, {
          tenant_id: docTenant.trim() || "default",
          doc_key: docKey.trim(),
          title: docTitle.trim(),
          content: docContent,
          doc_type: docType.trim() || "runbook",
          role_scope: scopes.length > 0 ? scopes : ["default"],
        });
        setIngestMessage({
          type: "success",
          text: res.skipped_unchanged
            ? `Document "${res.doc_key}" unchanged (v${res.version}).`
            : `Ingested "${res.doc_key}" v${res.version} (${res.chunks_created} chunks).`,
        });
      } else {
        if (!pdfFile) {
          setIngestMessage({ type: "error", text: "Please select a PDF file." });
          setIsIngesting(false);
          return;
        }
        const fd = new FormData();
        fd.append("file", pdfFile);
        fd.append("tenant_id", docTenant.trim() || "default");
        fd.append("doc_key", docKey.trim());
        fd.append("title", docTitle.trim());
        fd.append("doc_type", docType.trim() || "runbook");
        fd.append("role_scope", scopes.join(",") || "default");

        const res = await ingestKnowledgePdf(token, fd);
        setIngestMessage({
          type: "success",
          text: `Ingested PDF "${res.doc_key}" v${res.version} (${res.chunks_created} chunks).`,
        });
      }
      await loadDocuments();
    } catch (err) {
      setIngestMessage({
        type: "error",
        text: err instanceof Error ? err.message : "Ingestion failed",
      });
    } finally {
      setIsIngesting(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card className="border-border bg-card shadow-none">
        <CardContent className="pt-5">
          <form onSubmit={handleSearch} className="flex flex-wrap items-end gap-3">
            <div className="min-w-[240px] flex-1 space-y-1.5">
              <Label htmlFor="kb-query" className="text-xs">
                Hybrid RAG Search (pgvector + BM25 RRF)
              </Label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  id="kb-query"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Query runbooks, policies, incident playbooks…"
                  className="pl-9 shadow-none"
                />
              </div>
            </div>

            <div className="w-36 space-y-1.5">
              <Label htmlFor="kb-tenant" className="text-xs">
                Tenant ID
              </Label>
              <Input
                id="kb-tenant"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                placeholder="default"
              />
            </div>

            <div className="w-40 space-y-1.5">
              <Label htmlFor="kb-scopes" className="text-xs">
                Role Scopes
              </Label>
              <Input
                id="kb-scopes"
                value={roleScopes}
                onChange={(e) => setRoleScopes(e.target.value)}
                placeholder="default, sre"
              />
            </div>

            <Button type="submit" disabled={isSearching || !query.trim()}>
              {isSearching ? "Searching…" : "Search KB"}
            </Button>

            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setIngestMessage(null);
                setIngestOpen(true);
              }}
            >
              <Plus className="mr-1.5 h-4 w-4" />
              Ingest Document
            </Button>
          </form>
        </CardContent>
      </Card>

      {searchError && (
        <Alert variant="destructive" className="border-rose-200 bg-rose-50 text-rose-800">
          <AlertDescription className="text-xs">{searchError}</AlertDescription>
        </Alert>
      )}

      {!hasSearched ? (
        documents.length > 0 ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between px-0.5">
              <p className="micro-label text-muted-foreground">
                INDEXED DOCUMENTS ({documents.length})
              </p>
            </div>
            {documents.map((doc) => (
              <Card key={doc.id} className="border-border bg-card shadow-none">
                <CardHeader className="py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <CardTitle className="text-sm font-semibold">
                        {doc.title}
                      </CardTitle>
                      <Badge variant="secondary" className="font-mono text-[11px] font-normal">
                        {doc.doc_key}
                      </Badge>
                      <button
                        type="button"
                        onClick={() => setTenantId(doc.tenant_id)}
                        title="Use this tenant ID for search"
                        className="rounded-sm border border-border bg-muted/50 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                      >
                        tenant: {doc.tenant_id}
                      </button>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="font-mono text-[11px] font-normal">
                        {doc.doc_type} · v{doc.version}
                      </Badge>
                      <Badge
                        variant="outline"
                        className="rounded-sm border-[#c5d9cd] bg-[#ebf2ee] font-mono text-[11px] text-[#2b5b45] tabular-nums"
                      >
                        {doc.chunk_count} chunks
                      </Badge>
                    </div>
                  </div>
                </CardHeader>
              </Card>
            ))}
          </div>
        ) : (
          <Card className="border-border bg-card shadow-none">
            <CardContent className="flex flex-col items-center justify-center py-14 text-center">
              <p className="micro-label text-muted-foreground">RETRIEVAL INDEX</p>
              <p className="mt-2 font-serif text-lg font-normal text-foreground">
                {isLoadingDocs
                  ? "Loading indexed documents…"
                  : "Search or ingest knowledge documents"}
              </p>
              <p className="mt-1 max-w-md text-xs text-muted-foreground">
                Test RBAC-scoped hybrid retrieval across company runbooks and policies, or ingest new Markdown and PDF documents.
              </p>
            </CardContent>
          </Card>
        )
      ) : results.length === 0 ? (
        <Card className="border-border bg-card shadow-none">
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            No matching chunks found for &ldquo;{query}&rdquo; in tenant{" "}
            <code className="font-mono text-foreground">{tenantId}</code>.
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {results.map((chunk) => (
            <Card key={chunk.chunk_id} className="border-border bg-card shadow-none">
              <CardHeader className="pb-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <CardTitle className="text-sm font-semibold">
                      {chunk.title}
                    </CardTitle>
                    <Badge variant="secondary" className="font-mono text-[11px] font-normal">
                      {chunk.doc_key}
                    </Badge>
                  </div>
                  <Badge
                    variant="outline"
                    className="rounded-sm border-[#c5d9cd] bg-[#ebf2ee] font-mono text-[11px] text-[#2b5b45] tabular-nums"
                  >
                    RRF {chunk.rrf_score.toFixed(4)}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent>
                <p className="whitespace-pre-wrap text-xs leading-relaxed text-foreground/85">
                  {chunk.content}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Ingest Document Dialog */}
      <Dialog open={ingestOpen} onOpenChange={setIngestOpen}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle className="text-base">Ingest Knowledge Document</DialogTitle>
            <DialogDescription className="text-xs">
              Add or version a runbook, policy, or reference document into the hybrid RAG index.
            </DialogDescription>
          </DialogHeader>

          <Tabs
            value={ingestTab}
            onValueChange={(v) => setIngestTab(v as "text" | "pdf")}
          >
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="text">Text / Markdown</TabsTrigger>
              <TabsTrigger value="pdf">
                <FileUp className="mr-1.5 h-3.5 w-3.5" />
                PDF Upload
              </TabsTrigger>
            </TabsList>

            <form onSubmit={handleIngest} className="mt-4 space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label htmlFor="doc-key">Document Key</Label>
                  <Input
                    id="doc-key"
                    required
                    value={docKey}
                    onChange={(e) => setDocKey(e.target.value)}
                    placeholder="runbook-502-gateway"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="doc-title">Title</Label>
                  <Input
                    id="doc-title"
                    required
                    value={docTitle}
                    onChange={(e) => setDocTitle(e.target.value)}
                    placeholder="Gateway 502 Triage Runbook"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div className="space-y-1.5">
                  <Label htmlFor="doc-tenant">Tenant ID</Label>
                  <Input
                    id="doc-tenant"
                    value={docTenant}
                    onChange={(e) => setDocTenant(e.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="doc-type">Doc Type</Label>
                  <Input
                    id="doc-type"
                    value={docType}
                    onChange={(e) => setDocType(e.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="doc-scopes">Role Scope</Label>
                  <Input
                    id="doc-scopes"
                    value={docScopes}
                    onChange={(e) => setDocScopes(e.target.value)}
                  />
                </div>
              </div>

              <TabsContent value="text" className="mt-0 space-y-1.5">
                <Label htmlFor="doc-content">Content</Label>
                <Textarea
                  id="doc-content"
                  required={ingestTab === "text"}
                  value={docContent}
                  onChange={(e) => setDocContent(e.target.value)}
                  rows={7}
                  placeholder="Paste markdown or plain text runbook content…"
                />
              </TabsContent>

              <TabsContent value="pdf" className="mt-0 space-y-1.5">
                <Label htmlFor="doc-pdf">PDF File</Label>
                <Input
                  id="doc-pdf"
                  type="file"
                  accept="application/pdf"
                  onChange={(e) => setPdfFile(e.target.files?.[0] ?? null)}
                />
              </TabsContent>

              {ingestMessage && (
                <Alert
                  variant={ingestMessage.type === "error" ? "destructive" : "default"}
                  className={
                    ingestMessage.type === "error"
                      ? "border-rose-200 bg-rose-50 text-rose-800"
                      : "border-emerald-200 bg-emerald-50 text-emerald-800"
                  }
                >
                  <AlertDescription className="text-xs">
                    {ingestMessage.text}
                  </AlertDescription>
                </Alert>
              )}

              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setIngestOpen(false)}
                >
                  Close
                </Button>
                <Button type="submit" disabled={isIngesting}>
                  {isIngesting ? "Ingesting…" : "Ingest Document"}
                </Button>
              </DialogFooter>
            </form>
          </Tabs>
        </DialogContent>
      </Dialog>
    </div>
  );
}
