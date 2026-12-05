import React, { useState } from "react";
import { router } from "expo-router";
import { Action, Field } from "../components/common/UI";
import { AuthFrame, AuthLink, Feedback, PasswordField, useSubmission } from "../components/auth/AuthUI";
import { useAuth } from "../contexts/AuthContext";
import { validEmail } from "../services/authValidation";
export default function Login() {
  const auth = useAuth(), submit = useSubmission();
  const [email, setEmail] = useState(""), [password, setPassword] = useState("");
  const [url, setUrl] = useState(auth.baseUrl || process.env.EXPO_PUBLIC_API_BASE_URL || ""), [configure, setConfigure] = useState(!auth.baseUrl);
  return <AuthFrame title="Welcome Back" description="Sign in to your PBL6 account.">
    <Feedback error>{submit.error || auth.error}</Feedback>
    <Action onPress={() => setConfigure(!configure)}>{configure ? "Hide connection settings" : "Backend connection"}</Action>
    {configure && <><Field label="Backend base URL" value={url} onChangeText={setUrl} placeholder="https://your-backend.example" autoCapitalize="none" autoCorrect={false} keyboardType="url" editable={!submit.busy && !process.env.EXPO_PUBLIC_API_BASE_URL} />
      <Action disabled={submit.busy} onPress={() => void submit.run(async () => { await auth.configure(url); setConfigure(false); })}>Save connection</Action></>}
    {auth.phase === "unavailable" && <Action disabled={submit.busy} onPress={() => void submit.run(auth.retry)}>Retry session check</Action>}
    <Field label="Email" value={email} onChangeText={setEmail} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" autoComplete="email" maxLength={254} editable={!submit.busy} style={{ minHeight: 50 }} />
    <PasswordField label="Password" value={password} onChangeText={setPassword} disabled={submit.busy} />
    <Action tone="primary" disabled={submit.busy} onPress={() => void submit.run(async () => {
      if (!validEmail(email) || !password || password.length > 128) throw new Error("Enter a valid email and password.");
      await auth.login(email, password); setPassword(""); // Auth-aware Router opens Dashboard only after a verified response.
    })}>{submit.busy ? "Signing in…" : "Sign In"}</Action>
    <AuthLink to="/forgot-password">Forgot Password?</AuthLink>
    <Action disabled={submit.busy} onPress={() => router.push("/register")}>Create Account</Action>
  </AuthFrame>;
}
