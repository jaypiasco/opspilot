"use client";

import { useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Lock,
  Loader2,
  ShieldCheck,
  Sparkles,
  Terminal,
} from "lucide-react";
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
    label: "Human-in-the-Loop",
    detail: "Inspect, edit, and sign off on interrupted LangGraph tool calls.",
    icon: ShieldCheck,
  },
  {
    code: "02 / EVALUATION",
    label: "Shadow Model Evals",
    detail: "Side-by-side latency, token spend, and quality scoring.",
    icon: Sparkles,
  },
  {
    code: "03 / AUDIT TRAIL",
    label: "Immutable Security Log",
    detail: "Deterministic record of PII masking, policy gates, and decisions.",
    icon: Terminal,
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
            <div className="flex items-baseline gap-2">
              <span className="font-serif text-xl font-medium tracking-tight text-foreground">
                OpsPilot
              </span>
              <span className="micro-label text-muted-foreground" translate="no">
                CONTROL PLANE
              </span>
            </div>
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
          <p className="micro-label text-primary">
            OPERATOR AUTHENTICATION &amp; ACCESS
          </p>
          <h1 className="font-serif text-4xl font-normal leading-[1.12] tracking-[-0.02em] text-foreground text-balance sm:text-5xl">
            Calm authority for autonomous operations.
          </h1>
          <p className="max-w-lg text-base leading-relaxed text-muted-foreground">
            Sign in to review pending tool interventions, compare shadow model
            telemetry, and audit security gate decisions across your
            production workflows.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 border-t border-border pt-8 sm:grid-cols-3">
          {TELEMETRY_PILLARS.map(({ code, label, detail, icon: Icon }) => (
            <div key={code} className="space-y-1.5">
              <div className="flex items-center gap-1.5">
                <Icon className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span className="micro-label text-[10px] text-muted-foreground">
                  {code}
                </span>
              </div>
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
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Lock className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span className="micro-label text-muted-foreground">
                OPERATOR SESSION
              </span>
            </div>
            <h2 className="font-serif text-2xl font-normal tracking-tight text-foreground">
              Sign in to OpsPilot
            </h2>
            <p className="text-xs leading-relaxed text-muted-foreground">
              Authenticate with your organization SSO or authorized operator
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
                <>
                  <svg
                    className="mr-2 h-4 w-4"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <path
                      d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                      fill="#4285F4"
                    />
                    <path
                      d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                      fill="#34A853"
                    />
                    <path
                      d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"
                      fill="#FBBC05"
                    />
                    <path
                      d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                      fill="#EA4335"
                    />
                  </svg>
                  Continue with Google
                </>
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

          <p className="font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
            OpsPilot Control Plane · v0.1.0 · Zero-Trust Session
          </p>
        </div>
      </main>
    </div>
  );
}
