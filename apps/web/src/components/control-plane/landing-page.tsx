"use client";

import Link from "next/link";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Lock,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { HealthStatus } from "@/lib/api";

interface LandingPageProps {
  health: HealthStatus | null;
  healthError: boolean;
}

const CAPABILITIES = [
  {
    code: "01 / HITL QUEUE",
    title: "Human-in-the-Loop Governance",
    description:
      "Intercept high-risk LangGraph tool calls before execution. Inspect structured payloads, edit arguments inline, and record deterministic approvals.",
    icon: Activity,
  },
  {
    code: "02 / SHADOW EVALS",
    title: "Shadow Model Telemetry",
    description:
      "Benchmark primary and candidate models in parallel across live production traffic—tracking latency deltas, token spend, and quality parity.",
    icon: Sparkles,
  },
  {
    code: "03 / SECURITY & AUDIT",
    title: "Immutable Audit Trail",
    description:
      "Every PII redaction, prompt-injection block, and operator sign-off is captured in an inspectable, tamper-evident operational ledger.",
    icon: ShieldAlert,
  },
  {
    code: "04 / KNOWLEDGE BASE",
    title: "RBAC-Scoped Hybrid RAG",
    description:
      "Query pgvector + BM25 reciprocal rank fusion chunks scoped by tenant and role, and ingest markdown or PDF runbooks directly.",
    icon: BookOpen,
  },
];

export function LandingPage({ health, healthError }: LandingPageProps) {
  const dbConnected = health?.database === "connected";

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Top Hairline Navigation */}
      <header className="border-b border-border bg-background">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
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
            <span
              className="hidden micro-label text-muted-foreground sm:inline-block"
              translate="no"
            >
              CONTROL PLANE
            </span>
          </div>

          <div className="flex items-center gap-4">
            <div className="hidden items-center gap-2 rounded-sm border border-border bg-secondary px-2.5 py-1 sm:flex">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  healthError
                    ? "bg-[#ba1a1a]"
                    : dbConnected
                      ? "bg-[#2b5b45]"
                      : "bg-[#b45309]"
                }`}
                aria-hidden="true"
              />
              <span className="micro-label text-[10px] text-muted-foreground">
                {healthError
                  ? "API OFFLINE"
                  : dbConnected
                    ? "SYSTEM LIVE"
                    : "STANDBY"}
              </span>
            </div>

            <Link
              href="/login"
              className={cn(
                buttonVariants({ size: "sm" }),
                "h-8 bg-primary px-3.5 text-xs font-medium text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
              )}
            >
              <Lock className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              Operator Sign In
            </Link>
          </div>
        </div>
      </header>

      {/* Main Editorial Hero */}
      <main id="main-content" className="mx-auto max-w-6xl px-6 py-16 sm:py-24">
        <div className="grid grid-cols-1 gap-12 lg:grid-cols-12 lg:items-end">
          <div className="space-y-6 lg:col-span-8">
            <p className="micro-label text-primary">
              AUTONOMOUS OPERATIONS CONTROL PLANE · V0.1.0
            </p>
            <h1 className="font-serif text-4xl font-normal leading-[1.08] tracking-[-0.02em] text-foreground text-balance sm:text-6xl">
              Editorial clarity for{" "}
              <span className="italic text-primary">human-in-the-loop</span> AI
              operations.
            </h1>
            <p className="max-w-2xl text-base leading-relaxed text-muted-foreground sm:text-lg">
              OpsPilot unifies LangGraph tool-call approvals, shadow model
              evaluations, security gate telemetry, and RBAC-scoped retrieval
              in a single, distraction-free workspace.
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-2">
              <Link
                href="/login"
                className={cn(
                  buttonVariants({ size: "lg" }),
                  "h-10 bg-primary px-5 text-sm font-medium text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
                )}
              >
                Sign In to Control Plane
                <ArrowRight className="ml-2 h-4 w-4" aria-hidden="true" />
              </Link>
              <span className="font-mono text-[11px] uppercase tracking-[0.1em] text-muted-foreground">
                SSO &amp; Operator Credentials Supported
              </span>
            </div>
          </div>

          {/* Right Technical Readout */}
          <div className="rounded-md border border-border bg-secondary/70 p-5 lg:col-span-4">
            <div className="flex items-center justify-between border-b border-border pb-3">
              <span className="micro-label text-muted-foreground">
                RUNTIME TOPOLOGY
              </span>
              <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-primary">
                ACTIVE
              </span>
            </div>
            <dl className="mt-4 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Orchestration</dt>
                <dd className="font-mono text-foreground" translate="no">
                  LangGraph + HITL
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Retrieval Engine</dt>
                <dd className="font-mono text-foreground" translate="no">
                  pgvector + BM25 RRF
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Security Gate</dt>
                <dd className="font-mono text-foreground" translate="no">
                  PII + Policy Guard
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Evaluation Mode</dt>
                <dd className="font-mono text-foreground" translate="no">
                  Async Shadow A/B
                </dd>
              </div>
            </dl>
          </div>
        </div>

        {/* 4-Column Architectural Pillars */}
        <section
          aria-label="Core capabilities"
          className="mt-16 grid grid-cols-1 border-t border-l border-border sm:grid-cols-2 lg:grid-cols-4"
        >
          {CAPABILITIES.map(({ code, title, description, icon: Icon }) => (
            <div
              key={code}
              className="flex flex-col justify-between border-r border-b border-border bg-card p-6"
            >
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="micro-label text-[10px] text-muted-foreground">
                    {code}
                  </span>
                  <Icon
                    className="h-4 w-4 text-primary"
                    aria-hidden="true"
                  />
                </div>
                <h2 className="font-serif text-xl font-normal tracking-tight text-foreground">
                  {title}
                </h2>
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {description}
                </p>
              </div>
            </div>
          ))}
        </section>
      </main>
    </div>
  );
}
