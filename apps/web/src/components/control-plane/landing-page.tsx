"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { Reveal } from "@/components/control-plane/reveal";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const CAPABILITIES = [
  {
    code: "01 / APPROVAL QUEUE",
    title: "Pause before side effects",
    description:
      "High-impact tool calls suspend at the LangGraph checkpoint. Operators inspect the exact JSON payload, edit fields inline, or reject with a reason.",
  },
  {
    code: "02 / SHADOW EVALS",
    title: "Benchmark on live traffic",
    description:
      "Mirror production prompts to a candidate model in the background. Compare real latency, token spend, and quality scores before you switch.",
  },
  {
    code: "03 / SECURITY LEDGER",
    title: "Trace every gate decision",
    description:
      "Every PII redaction, prompt-injection block, and operator sign-off lands in an immutable audit log you can filter by actor, tenant, or outcome.",
  },
  {
    code: "04 / HYBRID RETRIEVAL",
    title: "Scoped company knowledge",
    description:
      "Combine pgvector similarity with BM25 rank fusion under strict tenant and role scopes. Test retrieval quality or ingest new runbooks directly.",
  },
];

const PIPELINE_STEPS = [
  {
    step: "STEP 01",
    label: "INGEST & SCRUB",
    title: "Sanitize untrusted signals at the boundary",
    detail:
      "Inbound Slack threads, webhooks, and email events pass through deterministic PII masking and injection checks before touching a model context.",
    meta: "PII_MASKED · LATENCY 14 MS",
  },
  {
    step: "STEP 02",
    label: "CHECKPOINT & REVIEW",
    title: "Hold sensitive tool calls for human sign-off",
    detail:
      "When an agent proposes a customer reply, Jira ticket, or CMS draft, execution pauses cleanly. Nothing external mutates until an operator approves.",
    meta: "HITL_INTERRUPT · THREAD SAVED",
  },
  {
    step: "STEP 03",
    label: "SHADOW & AUDIT",
    title: "Measure candidate models without user risk",
    detail:
      "Shadow runs execute asynchronously alongside the primary path, recording cost and latency deltas while every decision is written to the audit trail.",
    meta: "ASYNC_EVAL · LEDGER APPENDED",
  },
];

const SHADOW_SPECIMEN = [
  {
    workflow: "incident_triage_v2",
    primaryModel: "gemini-2.5-flash",
    shadowModel: "gpt-4o-mini",
    primaryMs: 418,
    shadowMs: 612,
    costDelta: "-$0.00042",
    parity: "96%",
    parityPct: 96,
  },
  {
    workflow: "customer_escalation",
    primaryModel: "gemini-2.5-flash",
    shadowModel: "claude-3.5-haiku",
    primaryMs: 534,
    shadowMs: 489,
    costDelta: "+$0.00018",
    parity: "94%",
    parityPct: 94,
  },
  {
    workflow: "runbook_rag_synthesis",
    primaryModel: "gemini-2.5-flash",
    shadowModel: "llama-3.1-70b",
    primaryMs: 392,
    shadowMs: 740,
    costDelta: "-$0.00061",
    parity: "91%",
    parityPct: 91,
  },
];

export function LandingPage() {
  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Top Hairline Navigation */}
      <header className="border-b border-border bg-background">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <Link
            href="/"
            className="inline-flex items-center gap-3 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary"
          >
            <img
              src="/opspilot-icon.png"
              alt="OpsPilot"
              width={30}
              height={30}
              className="h-7.5 w-7.5 rounded-sm border border-border object-cover"
            />
            <span className="font-serif text-lg font-medium tracking-tight text-foreground">
              OpsPilot
            </span>
          </Link>

          <Link
            href="/login"
            className={cn(
              buttonVariants({ size: "sm" }),
              "h-8 bg-primary px-4 text-xs font-medium text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
            )}
          >
            Sign in
          </Link>
        </div>
      </header>

      <main id="main-content">
        {/* Hero & Interactive Specimen */}
        <section className="mx-auto max-w-6xl px-6 pb-16 pt-14 sm:pb-24 sm:pt-20">
          <div className="grid grid-cols-1 gap-12 lg:grid-cols-12 lg:items-start">
            <div className="animate-editorial-settle space-y-6 lg:col-span-7 lg:pt-4">
              <p className="micro-label text-primary">
                PRODUCTION AGENT GOVERNANCE
              </p>
              <h1 className="font-serif text-4xl font-normal leading-[1.08] tracking-[-0.02em] text-foreground text-balance sm:text-6xl">
                Human judgment at the{" "}
                <span className="italic text-primary">speed</span> of your
                agents.
              </h1>
              <p className="max-w-xl text-base leading-relaxed text-muted-foreground sm:text-lg">
                When an AI agent is about to email a customer, open a Jira
                incident, or publish a draft, someone on your team should see it
                first. OpsPilot pauses the graph, puts the exact payload in
                front of an operator, and logs every decision.
              </p>

              <div className="pt-2">
                <Link
                  href="/login"
                  className={cn(
                    buttonVariants({ size: "lg" }),
                    "h-10 bg-primary px-5 text-sm font-medium text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
                  )}
                >
                  Open Workspace
                  <ArrowRight className="ml-2 h-4 w-4" aria-hidden="true" />
                </Link>
              </div>
            </div>

            {/* Paused Tool-Call Specimen */}
            <div
              style={{ animationDelay: "100ms" }}
              className="animate-editorial-settle rounded-md border border-border bg-secondary/60 p-5 lg:col-span-5"
            >
              <div className="flex items-center justify-between border-b border-border pb-3">
                <span className="micro-label text-muted-foreground">
                  CHECKPOINT INTERRUPT · #THR-8492
                </span>
                <span className="rounded-sm border border-[#e6c9a2] bg-[#fdf6ec] px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-[#b45309]">
                  Awaiting Sign-Off
                </span>
              </div>

              <div className="mt-4 space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-xs font-medium text-foreground">
                    create_jira_ticket
                  </span>
                  <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                    tenant: acme-prod
                  </span>
                </div>

                <div className="rounded-sm border border-border bg-card p-3.5 font-mono text-[11px] leading-relaxed text-foreground">
                  <div className="text-muted-foreground">{"{"}</div>
                  <div className="pl-3">
                    <span className="text-primary">&quot;project&quot;</span>:{" "}
                    <span>&quot;OPS&quot;</span>,
                  </div>
                  <div className="pl-3">
                    <span className="text-primary">&quot;issue_type&quot;</span>:{" "}
                    <span>&quot;Incident&quot;</span>,
                  </div>
                  <div className="pl-3">
                    <span className="text-primary">&quot;summary&quot;</span>:{" "}
                    <span>&quot;Webhook queue latency spike on eu-west&quot;</span>,
                  </div>
                  <div className="pl-3">
                    <span className="text-primary">&quot;reporter&quot;</span>:{" "}
                    <span className="text-[#b45309]">&quot;[REDACTED_EMAIL]&quot;</span>
                  </div>
                  <div className="text-muted-foreground">{"}"}</div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                  <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
                    PII SCRUBBED · SHADOW READY
                  </span>
                  <div className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.1em]">
                    <span className="rounded-sm border border-border bg-card px-2 py-1 text-muted-foreground">
                      Edit
                    </span>
                    <span className="rounded-sm border border-[#c5d9cd] bg-[#ebf2ee] px-2 py-1 text-[#2b5b45]">
                      Approve
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 4-Column Architectural Capabilities */}
        <section
          aria-label="Core capabilities"
          className="border-y border-border bg-card"
        >
          <div className="mx-auto grid max-w-6xl grid-cols-1 divide-y divide-border sm:grid-cols-2 sm:divide-x sm:divide-y-0 lg:grid-cols-4">
            {CAPABILITIES.map(({ code, title, description }, idx) => (
              <Reveal key={code} delayMs={idx * 70} className="h-full">
                <div className="space-y-3 p-6 sm:p-7">
                  <p className="micro-label text-[10px] text-muted-foreground">
                    {code}
                  </p>
                  <h2 className="font-serif text-xl font-normal tracking-tight text-foreground">
                    {title}
                  </h2>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    {description}
                  </p>
                </div>
              </Reveal>
            ))}
          </div>
        </section>

        {/* Execution Pipeline (3-Step Editorial Walkthrough) */}
        <section className="mx-auto max-w-6xl px-6 py-16 sm:py-24">
          <Reveal className="mb-10 max-w-2xl space-y-3">
            <p className="micro-label text-primary">EXECUTION PIPELINE</p>
            <h2 className="font-serif text-3xl font-normal tracking-tight text-foreground text-balance sm:text-4xl">
              From raw signal to audited action in three deterministic stages.
            </h2>
          </Reveal>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            {PIPELINE_STEPS.map(({ step, label, title, detail, meta }, idx) => (
              <Reveal key={step} delayMs={idx * 70} className="flex">
                <div className="flex w-full flex-col justify-between rounded-md border border-border bg-card p-6">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between border-b border-border pb-3">
                      <span className="micro-label text-primary">{step}</span>
                      <span className="micro-label text-[10px] text-muted-foreground">
                        {label}
                      </span>
                    </div>
                    <h3 className="font-serif text-xl font-normal tracking-tight text-foreground">
                      {title}
                    </h3>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      {detail}
                    </p>
                  </div>
                  <p className="mt-6 border-t border-border pt-3 font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
                    {meta}
                  </p>
                </div>
              </Reveal>
            ))}
          </div>
        </section>

        {/* Shadow Model Telemetry Preview */}
        <section className="border-t border-border bg-secondary/50">
          <div className="mx-auto grid max-w-6xl grid-cols-1 gap-10 px-6 py-16 lg:grid-cols-12 lg:items-center lg:py-20">
            <Reveal className="space-y-4 lg:col-span-5">
              <p className="micro-label text-primary">SHADOW TELEMETRY</p>
              <h2 className="font-serif text-3xl font-normal tracking-tight text-foreground text-balance">
                Measure model swaps against real workloads, not toy evals.
              </h2>
              <p className="text-sm leading-relaxed text-muted-foreground">
                Every workflow can run a shadow candidate in parallel without
                blocking the primary response. Inspect latency deltas, per-run
                cost, and quality parity before promoting a new model.
              </p>
            </Reveal>

            <Reveal delayMs={70} className="lg:col-span-7">
              <div className="rounded-md border border-border bg-card">
                <div className="flex items-center justify-between border-b border-border px-4 py-3">
                  <span className="micro-label text-muted-foreground">
                    SHADOW MODEL COMPARISON
                  </span>
                  <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground">
                    PRIMARY VS CANDIDATE
                  </span>
                </div>
                <div className="divide-y divide-border">
                  {SHADOW_SPECIMEN.map((row, idx) => (
                    <Reveal
                      key={row.workflow}
                      delayMs={idx * 50}
                      className="grid grid-cols-12 items-center gap-2 px-4 py-3 text-xs"
                    >
                      <div className="col-span-5 min-w-0">
                        <p className="truncate font-medium text-foreground">
                          {row.workflow}
                        </p>
                        <p className="truncate font-mono text-[11px] text-muted-foreground">
                          {row.primaryModel} → {row.shadowModel}
                        </p>
                      </div>
                      <Reveal
                        delayMs={idx * 50 + 60}
                        className="col-span-4 space-y-1 font-mono text-[11px] text-muted-foreground tabular-nums"
                      >
                        <div>
                          <span className="text-foreground">
                            {row.primaryMs} ms
                          </span>{" "}
                          vs {row.shadowMs} ms
                        </div>
                        <div className="h-1 w-full overflow-hidden rounded-[1px] bg-secondary">
                          <Reveal
                            variant="bar"
                            delayMs={idx * 50 + 110}
                            className="h-full"
                          >
                            <div
                              className="h-full bg-primary"
                              style={{ width: `${row.parityPct}%` }}
                            />
                          </Reveal>
                        </div>
                      </Reveal>
                      <Reveal
                        delayMs={idx * 50 + 90}
                        className="col-span-3 flex items-center justify-end gap-2 tabular-nums"
                      >
                        <span className="font-mono text-[11px] text-primary">
                          {row.costDelta}
                        </span>
                        <span className="rounded-sm border border-[#c5d9cd] bg-[#ebf2ee] px-1.5 py-0.5 font-mono text-[10px] text-[#2b5b45]">
                          {row.parity}
                        </span>
                      </Reveal>
                    </Reveal>
                  ))}
                </div>
              </div>
            </Reveal>
          </div>
        </section>

        {/* Closing Editorial CTA */}
        <section className="border-t border-border bg-background">
          <Reveal className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-6 px-6 py-14 sm:flex-row sm:items-center">
            <div className="space-y-1.5">
              <p className="micro-label text-muted-foreground">
                READY TO REVIEW
              </p>
              <h2 className="font-serif text-2xl font-normal tracking-tight text-foreground sm:text-3xl">
                Step into the queue and inspect your first run.
              </h2>
            </div>
            <Link
              href="/login"
              className={cn(
                buttonVariants({ size: "lg" }),
                "h-10 shrink-0 bg-primary px-5 text-sm font-medium text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
              )}
            >
              Open Workspace
              <ArrowRight className="ml-2 h-4 w-4" aria-hidden="true" />
            </Link>
          </Reveal>
        </section>
      </main>
    </div>
  );
}
