"use client";

import { useState } from "react";
import { AlertCircle, Loader2, ShieldCheck } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { isCognitoConfigured, startGoogleSignIn } from "@/lib/cognito";

interface LoginScreenProps {
  authError: string;
  onLocalLogin?: (username: string, password: string) => Promise<void>;
  isSubmitting?: boolean;
}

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
    <div className="flex min-h-screen flex-col items-center justify-center bg-background px-4 py-12">
      <div className="w-full max-w-sm space-y-6">
        <div className="flex flex-col items-center text-center">
          <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg border border-border bg-card shadow-xs">
            <ShieldCheck className="h-5 w-5 text-primary" />
          </div>
          <h1 className="text-lg font-semibold tracking-tight text-foreground">
            Sign in to OpsPilot
          </h1>
        </div>

        <Card className="border-border bg-card shadow-xs">
          <CardContent className="space-y-4 pt-6">
            <Button
              type="button"
              variant="outline"
              className="w-full bg-card font-medium text-foreground hover:bg-slate-50"
              onClick={handleGoogleSignIn}
              disabled={!cognitoConfigured || isGoogleLoading || isSubmitting}
            >
              {isGoogleLoading || isSubmitting ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  {isGoogleLoading ? "Redirecting..." : "Logging in..."}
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
              <p className="text-center text-xs text-muted-foreground">
                Waking up backend &amp; verifying session...
              </p>
            )}

            {!cognitoConfigured && (
              <p className="text-xs text-muted-foreground">
                Google sign-in is not configured for this deployment.
              </p>
            )}

            {localAuthEnabled && onLocalLogin && (
              <>
                <div className="relative flex items-center py-0.5">
                  <Separator className="flex-1" />
                  <span className="px-2.5 text-[11px] uppercase tracking-wider text-muted-foreground">
                    local development
                  </span>
                  <Separator className="flex-1" />
                </div>
                <form onSubmit={handleLocalSubmit} className="space-y-3.5">
                  <div className="space-y-1.5">
                    <Label htmlFor="operator-username">Username</Label>
                    <Input
                      id="operator-username"
                      type="text"
                      autoComplete="username"
                      required
                      value={username}
                      onChange={(event) => setUsername(event.target.value)}
                      placeholder="Enter username"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="operator-password">Password</Label>
                    <Input
                      id="operator-password"
                      type="password"
                      autoComplete="current-password"
                      required
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                    />
                  </div>
                  <Button type="submit" className="w-full" disabled={isSubmitting}>
                    {isSubmitting ? "Signing in..." : "Sign In"}
                  </Button>
                </form>
              </>
            )}

            {displayError && (
              <Alert variant="destructive" className="border-rose-200 bg-rose-50 text-rose-800">
                <AlertCircle className="h-4 w-4 text-rose-600" />
                <AlertDescription className="text-xs">{displayError}</AlertDescription>
              </Alert>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
