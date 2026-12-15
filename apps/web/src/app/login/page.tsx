"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { LoginScreen } from "@/components/control-plane/login-screen";
import { loginOperator } from "@/lib/api";
import {
  clearCognitoSession,
  completeGoogleSignIn,
  getCognitoUsername,
} from "@/lib/cognito";

export default function LoginPage() {
  const router = useRouter();
  const [authError, setAuthError] = useState(() =>
    typeof window !== "undefined"
      ? new URLSearchParams(window.location.search).get("error_message") ?? ""
      : ""
  );
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    const url = new URL(window.location.href);
    const hasCallback =
      url.searchParams.has("code") ||
      url.searchParams.has("error") ||
      url.searchParams.has("error_description");

    if (!hasCallback) {
      if (url.searchParams.has("error_message")) {
        url.searchParams.delete("error_message");
        window.history.replaceState(null, "", url.pathname + url.search);
      }
      const existing = sessionStorage.getItem("opspilot_jwt");
      if (existing) {
        router.replace("/");
      }
      return;
    }

    sessionStorage.removeItem("opspilot_jwt");
    sessionStorage.removeItem("opspilot_user");

    void (async () => {
      setIsSubmitting(true);
      try {
        const tokens = await completeGoogleSignIn(url.toString());
        if (!active || !tokens) return;
        const username = getCognitoUsername(tokens.id_token);
        sessionStorage.setItem("opspilot_jwt", tokens.id_token);
        sessionStorage.setItem("opspilot_user", username);
        router.replace("/");
      } catch (err) {
        clearCognitoSession();
        if (!active) return;
        setAuthError(
          err instanceof Error ? err.message : "Failed to verify Google sign-in."
        );
      } finally {
        if (active) setIsSubmitting(false);
      }
    })();

    return () => {
      active = false;
    };
  }, [router]);

  async function handleLocalLogin(username: string, password: string) {
    setAuthError("");
    setIsSubmitting(true);
    try {
      const data = await loginOperator(username, password);
      sessionStorage.setItem("opspilot_jwt", data.access_token);
      sessionStorage.setItem("opspilot_user", data.username);
      router.replace("/");
    } catch (err) {
      setAuthError(
        err instanceof Error ? err.message : "Unable to reach FastAPI backend."
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <LoginScreen
      authError={authError}
      onLocalLogin={handleLocalLogin}
      isSubmitting={isSubmitting}
    />
  );
}
