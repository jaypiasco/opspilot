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
import { getApiBase, type HealthStatus } from "@/lib/api";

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

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    await onLogin(username, password);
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

          <CardContent>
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
