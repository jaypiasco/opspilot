"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertCircle, ArrowLeft, ArrowRight, Loader2 } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { isCognitoConfigured, startGoogleSignIn } from "@/lib/cognito";

interface LoginScreenProps {
  authError: string;
  onLocalLogin?: (username: string, password: string) => Promise<void>;
  isSubmitting?: boolean;
}

const TELEMETRY_PILLARS = [
  {
    code: "01 / GOVERNANCE",
    label: "Approval Queue",
    detail:
      "Inspect, edit, and sign off on paused LangGraph tool calls before they execute.",
  },
  {
    code: "02 / EVALUATION",
    label: "Shadow Evals",
    detail:
      "Compare primary and candidate models across real latency, spend, and quality.",
  },
  {
    code: "03 / AUDIT TRAIL",
    label: "Security Ledger",
    detail:
      "Review PII redactions, policy blocks, and every operator decision in one log.",
  },
];

export function LoginScreen({
  authError,
  onLocalLogin,
  isSubmitting = false,
}: LoginScreenProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [googleError, setGoogleError] = useState("");
  const [isGoogleLoading, setIsGoogleLoading] = useState(false);
  const cognitoConfigured = isCognitoConfigured();
  const localAuthEnabled =
    process.env.NEXT_PUBLIC_ENABLE_LOCAL_OPERATOR_AUTH === "true";

  async function handleGoogleSignIn() {
    setGoogleError("");
    setIsGoogleLoading(true);
    try {
      await startGoogleSignIn();
    } catch (err) {
      setGoogleError(
        err instanceof Error ? err.message : "Failed to start Google sign-in."
      );
      setIsGoogleLoading(false);
    }
  }

  async function handleLocalSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (onLocalLogin) await onLocalLogin(username, password);
  }

  const displayError = googleError || authError;

  return (
    <div className="min-h-screen bg-background text-foreground lg:grid lg:grid-cols-12">
      {/* Left Editorial Column */}
      <div className="flex flex-col justify-between border-b border-border px-6 py-8 sm:px-12 lg:col-span-7 lg:border-b-0 lg:border-r lg:px-16 lg:py-12">
        <div className="flex items-center justify-between">
          <Link
            href="/"
            className="inline-flex items-center gap-3 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary"
          >
            <img
              src="/opspilot-icon.png"
              alt="OpsPilot"
              width={32}
              height={32}
              className="h-8 w-8 rounded-sm border border-border object-cover"
            />
            <span className="font-serif text-xl font-medium tracking-tight text-foreground">
              OpsPilot
            </span>
          </Link>

          <Link
            href="/"
            className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-muted-foreground transition-colors hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Overview
          </Link>
        </div>

        <div className="my-12 max-w-xl space-y-6 lg:my-0">
          <p className="micro-label text-primary">OPERATOR ACCESS</p>
          <h1 className="font-serif text-4xl font-normal leading-[1.12] tracking-[-0.02em] text-foreground text-balance sm:text-5xl">
            Every agent action, reviewed before it runs.
          </h1>
          <p className="max-w-lg text-base leading-relaxed text-muted-foreground">
            Sign in to approve pending tool calls, track shadow model drift, and
            inspect security gate telemetry across your workspace.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-5 border-t border-border pt-8 sm:grid-cols-3">
          {TELEMETRY_PILLARS.map(({ code, label, detail }) => (
            <div key={code} className="space-y-1.5">
              <span className="micro-label block text-[10px] text-muted-foreground">
                {code}
              </span>
              <p className="text-sm font-medium text-foreground">{label}</p>
              <p className="text-xs leading-relaxed text-muted-foreground">
                {detail}
              </p>
            </div>
          ))}
        </div>
      </div>

      {/* Right Authentication Surface */}
      <main
        id="main-content"
        className="flex flex-col justify-center bg-secondary/70 px-6 py-12 sm:px-12 lg:col-span-5 lg:px-14"
      >
        <div className="mx-auto w-full max-w-sm space-y-6">
          <div className="space-y-1.5">
            <span className="micro-label block text-muted-foreground">
              OPERATOR SESSION
            </span>
            <h2 className="font-serif text-2xl font-normal tracking-tight text-foreground">
              Sign in to OpsPilot
            </h2>
            <p className="text-xs leading-relaxed text-muted-foreground">
              Use your organization Google account or local operator
              credentials.
            </p>
          </div>

          <div className="space-y-5 rounded-md border border-border bg-card p-6 shadow-none">
            <Button
              type="button"
              variant="outline"
              className="h-10 w-full border-border bg-background font-medium text-foreground shadow-none hover:bg-secondary"
              onClick={handleGoogleSignIn}
              disabled={!cognitoConfigured || isGoogleLoading || isSubmitting}
            >
              {isGoogleLoading || isSubmitting ? (
                <>
                  <Loader2
                    className="mr-2 h-4 w-4 animate-spin"
                    aria-hidden="true"
                  />
                  {isGoogleLoading ? "Redirecting…" : "Verifying session…"}
                </>
              ) : (
                "Continue with Google"
              )}
            </Button>

            {isSubmitting && !isGoogleLoading && (
              <p
                aria-live="polite"
                className="text-center font-mono text-[11px] text-muted-foreground"
              >
                Waking up backend &amp; verifying session…
              </p>
            )}

            {!cognitoConfigured && (
              <p className="text-xs text-muted-foreground">
                Google SSO is not configured for this deployment.
              </p>
            )}

            {localAuthEnabled && onLocalLogin && (
              <>
                <div className="relative flex items-center py-0.5">
                  <Separator className="flex-1" />
                  <span className="micro-label px-2.5 text-[10px] text-muted-foreground">
                    Local Operator
                  </span>
                  <Separator className="flex-1" />
                </div>

                <form onSubmit={handleLocalSubmit} className="space-y-4">
                  <div className="space-y-1.5">
                    <Label
                      htmlFor="operator-username"
                      className="micro-label text-[10px] text-muted-foreground"
                    >
                      Username
                    </Label>
                    <Input
                      id="operator-username"
                      name="username"
                      type="text"
                      autoComplete="username"
                      spellCheck={false}
                      required
                      value={username}
                      onChange={(event) => setUsername(event.target.value)}
                      placeholder="admin…"
                      className="h-9 bg-background shadow-none"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label
                      htmlFor="operator-password"
                      className="micro-label text-[10px] text-muted-foreground"
                    >
                      Password
                    </Label>
                    <Input
                      id="operator-password"
                      name="password"
                      type="password"
                      autoComplete="current-password"
                      required
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                      placeholder="••••••••"
                      className="h-9 bg-background shadow-none"
                    />
                  </div>
                  <Button
                    type="submit"
                    className="h-9 w-full bg-primary text-primary-foreground shadow-none hover:bg-[#1f4f3a]"
                    disabled={isSubmitting}
                  >
                    {isSubmitting ? (
                      <>
                        <Loader2
                          className="mr-2 h-3.5 w-3.5 animate-spin"
                          aria-hidden="true"
                        />
                        Signing in…
                      </>
                    ) : (
                      <>
                        Sign In
                        <ArrowRight
                          className="ml-2 h-3.5 w-3.5"
                          aria-hidden="true"
                        />
                      </>
                    )}
                  </Button>
                </form>
              </>
            )}

            {displayError && (
              <Alert
                variant="destructive"
                aria-live="polite"
                className="border-[#e8b4b4] bg-[#fdf2f2] text-[#93000a] shadow-none"
              >
                <AlertCircle
                  className="h-4 w-4 text-[#ba1a1a]"
                  aria-hidden="true"
                />
                <AlertDescription className="text-xs">
                  {displayError}
                </AlertDescription>
              </Alert>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
