const STATE_KEY = "opspilot_cognito_state";
const VERIFIER_KEY = "opspilot_cognito_verifier";

interface CognitoConfig {
  domain: string;
  clientId: string;
  redirectUri: string;
  logoutUri?: string;
}

export interface CognitoTokenResponse {
  id_token: string;
  access_token: string;
  expires_in: number;
  token_type: "Bearer";
}

let callbackExchange: Promise<CognitoTokenResponse | null> | null = null;

function getCognitoConfig(): CognitoConfig | null {
  const domain = process.env.NEXT_PUBLIC_COGNITO_DOMAIN?.trim().replace(/\/+$/, "");
  const clientId = process.env.NEXT_PUBLIC_COGNITO_CLIENT_ID?.trim();
  const redirectUri = process.env.NEXT_PUBLIC_COGNITO_REDIRECT_URI?.trim();
  const logoutUri = process.env.NEXT_PUBLIC_COGNITO_LOGOUT_URI?.trim();
  if (!domain || !clientId || !redirectUri) return null;

  let parsedDomain: URL;
  try {
    parsedDomain = new URL(domain.includes("://") ? domain : `https://${domain}`);
  } catch {
    return null;
  }
  if (parsedDomain.protocol !== "https:") return null;
  return {
    domain: parsedDomain.origin,
    clientId,
    redirectUri,
    logoutUri: logoutUri || undefined,
  };
}

export function isCognitoConfigured(): boolean {
  return getCognitoConfig() !== null;
}

function toBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function startGoogleSignIn(): Promise<void> {
  const config = getCognitoConfig();
  if (!config) {
    throw new Error("Google sign-in is not configured for this deployment.");
  }

  const stateBytes = new Uint8Array(32);
  const verifierBytes = new Uint8Array(32);
  window.crypto.getRandomValues(stateBytes);
  window.crypto.getRandomValues(verifierBytes);
  const state = toBase64Url(stateBytes);
  const verifier = toBase64Url(verifierBytes);
  const challengeBytes = await window.crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(verifier)
  );
  const challenge = toBase64Url(new Uint8Array(challengeBytes));

  sessionStorage.setItem(STATE_KEY, state);
  sessionStorage.setItem(VERIFIER_KEY, verifier);

  const authorizeUrl = new URL("/oauth2/authorize", config.domain);
  authorizeUrl.search = new URLSearchParams({
    client_id: config.clientId,
    response_type: "code",
    scope: "openid email profile",
    redirect_uri: config.redirectUri,
    state,
    code_challenge_method: "S256",
    code_challenge: challenge,
    identity_provider: "Google",
  }).toString();
  window.location.assign(authorizeUrl);
}

async function exchangeGoogleSignInCode(
  callbackUrl: string
): Promise<CognitoTokenResponse | null> {
  const callback = new URL(callbackUrl);
  const error = callback.searchParams.get("error_description") || callback.searchParams.get("error");
  if (error) {
    throw new Error("Google sign-in was not completed. Please try again.");
  }

  const code = callback.searchParams.get("code");
  if (!code) return null;

  const config = getCognitoConfig();
  const expectedState = sessionStorage.getItem(STATE_KEY);
  const state = callback.searchParams.get("state");
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);

  if (!config || !expectedState || !state || state !== expectedState || !verifier) {
    throw new Error("Google sign-in could not be verified. Please try again.");
  }

  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: config.clientId,
    code,
    redirect_uri: config.redirectUri,
    code_verifier: verifier,
  });
  const response = await fetch(new URL("/oauth2/token", config.domain), {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error("Google sign-in could not be completed. Please try again.");
  }

  const tokens: Partial<CognitoTokenResponse> = await response.json();
  if (!tokens.id_token || !tokens.access_token || !tokens.expires_in) {
    throw new Error("Cognito returned an incomplete sign-in response.");
  }
  return tokens as CognitoTokenResponse;
}

export function completeGoogleSignIn(
  callbackUrl: string
): Promise<CognitoTokenResponse | null> {
  if (!callbackExchange) {
    callbackExchange = exchangeGoogleSignInCode(callbackUrl).finally(() => {
      callbackExchange = null;
    });
  }
  return callbackExchange;
}

export function clearCognitoSession(): void {
  sessionStorage.removeItem("opspilot_jwt");
  sessionStorage.removeItem("opspilot_user");
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
}

export function signOutCognito(): void {
  clearCognitoSession();
  const config = getCognitoConfig();
  if (!config?.logoutUri) return;

  const logoutUrl = new URL("/logout", config.domain);
  logoutUrl.search = new URLSearchParams({
    client_id: config.clientId,
    logout_uri: config.logoutUri,
  }).toString();
  window.location.assign(logoutUrl);
}

export function getCognitoUsername(idToken: string): string {
  const encodedPayload = idToken.split(".")[1];
  if (!encodedPayload) throw new Error("Cognito returned an invalid ID token.");
  const base64 = encodedPayload.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");
  const bytes = Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
  const claims = JSON.parse(new TextDecoder().decode(bytes)) as {
    email?: unknown;
    sub?: unknown;
  };
  if (typeof claims.email === "string") return claims.email;
  if (typeof claims.sub === "string") return claims.sub;
  throw new Error("Cognito returned an ID token without an operator identity.");
}
