"use client";

import { useState } from "react";
import { AlertCircle, ArrowRight, Lock, ShieldCheck } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { getApiBase, type HealthStatus } from "@/lib/api";
import { getSupabaseClient } from "@/lib/supabase";

interface LoginScreenProps {
  health: HealthStatus | null;
  healthError: boolean;
  onLogin: (username: string, password: string) => Promise<void>;
  authError: string;
  isSubmitting: boolean;
}

export function LoginScreen({
  health,
  healthError,
  onLogin,
  authError,
  isSubmitting,
}: LoginScreenProps) {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [googleError, setGoogleError] = useState("");
  const [isGoogleLoading, setIsGoogleLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    await onLogin(username, password);
  }

  async function handleGoogleSignIn() {
    setGoogleError("");
    setIsGoogleLoading(true);
    try {
      const supabase = getSupabaseClient();
      const { error } = await supabase.auth.signInWithOAuth({
        provider: "google",
        options: {
          redirectTo: window.location.origin,
        },
      });
      if (error) {
        setGoogleError(error.message);
        setIsGoogleLoading(false);
      }
    } catch (err) {
      setGoogleError(
        err instanceof Error ? err.message : "Failed to start Google sign-in."
      );
      setIsGoogleLoading(false);
    }
  }

  const dbConnected = health?.database === "connected";

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-background px-4 py-12">
      <div className="w-full max-w-md space-y-6">
        <div className="flex flex-col items-center text-center">
          <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-lg border border-border bg-card shadow-xs">
            <ShieldCheck className="h-5 w-5 text-primary" />
          </div>
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            OpsPilot Control Plane
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Operator sign-in for HITL approvals, shadow evals, and audit logs
          </p>
        </div>

        <Card className="border-border bg-card shadow-xs">
          <CardHeader className="space-y-1 pb-4">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base font-semibold">
                Operator Authentication
              </CardTitle>
              <Badge
                variant="outline"
                className={
                  healthError
                    ? "border-rose-200 bg-rose-50 text-rose-700"
                    : dbConnected
                      ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                      : "border-amber-200 bg-amber-50 text-amber-700"
                }
              >
                <span
                  className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full ${
                    healthError
                      ? "bg-rose-500"
                      : dbConnected
                        ? "bg-emerald-500"
                        : "bg-amber-500"
                  }`}
                />
                {healthError
                  ? "API Unreachable"
                  : dbConnected
                    ? "API & DB Ready"
                    : "DB Unreachable"}
              </Badge>
            </div>
            <CardDescription className="text-xs text-muted-foreground">
              Endpoint: <code className="font-mono text-foreground">{getApiBase()}</code>
            </CardDescription>
          </CardHeader>

          <CardContent className="space-y-4">
            <Button
              type="button"
              variant="outline"
              className="w-full bg-card font-medium text-foreground hover:bg-slate-50"
              onClick={handleGoogleSignIn}
              disabled={isSubmitting || isGoogleLoading}
            >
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
              {isGoogleLoading ? "Redirecting to Google..." : "Continue with Google"}
            </Button>

            {(authError || googleError) && (
              <Alert variant="destructive" className="border-rose-200 bg-rose-50 text-rose-800">
                <AlertCircle className="h-4 w-4 text-rose-600" />
                <AlertDescription className="text-xs">
                  {googleError || authError}
                </AlertDescription>
              </Alert>
            )}

            <div className="relative flex items-center py-1">
              <Separator className="flex-1" />
              <span className="px-2.5 text-[11px] uppercase tracking-wider text-muted-foreground">
                or credentials
              </span>
              <Separator className="flex-1" />
            </div>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="operator-username">Operator Username</Label>
                <Input
                  id="operator-username"
                  type="text"
                  autoComplete="username"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="admin"
                />
              </div>

              <div className="space-y-2">
                <Label htmlFor="operator-password">Password</Label>
                <Input
                  id="operator-password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter operator password"
                />
              </div>

              {authError && (
                <Alert variant="destructive" className="border-rose-200 bg-rose-50 text-rose-800">
                  <AlertCircle className="h-4 w-4 text-rose-600" />
                  <AlertDescription className="text-xs">{authError}</AlertDescription>
                </Alert>
              )}

              <Button type="submit" className="w-full" disabled={isSubmitting}>
                <Lock className="mr-2 h-4 w-4" />
                {isSubmitting ? "Signing in..." : "Sign In to Control Plane"}
                {!isSubmitting && <ArrowRight className="ml-2 h-4 w-4" />}
              </Button>
            </form>
          </CardContent>
        </Card>

        <p className="text-center text-xs text-muted-foreground">
          Authenticated sessions use short-lived JWTs stored in session storage.
        </p>
      </div>
    </div>
  );
}
