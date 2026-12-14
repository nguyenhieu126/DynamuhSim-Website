import React, { useState } from "react";
import { Action, Field, Label, Row } from "../components/common/UI";
import { AuthFrame, AuthLink, AuthTextAction, Feedback, PasswordField, useSubmission } from "../components/auth/AuthUI";
import { useAuth } from "../contexts/AuthContext";
import { validEmail } from "../services/authValidation";
export default function Login() {
  const auth = useAuth(), submit = useSubmission();
  const [email, setEmail] = useState(""), [password, setPassword] = useState("");
  return <AuthFrame title="Welcome Back" description="Sign in to your PBL6 account.">
    <Feedback error>{submit.error || auth.error}</Feedback>
    {auth.phase === "unavailable" && <AuthTextAction disabled={submit.busy} onPress={() => void submit.run(auth.retry)}>Retry session check</AuthTextAction>}
    <Field label="Email" value={email} onChangeText={setEmail} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" autoComplete="email" maxLength={254} editable={!submit.busy} style={{ minHeight: 50 }} />
    <PasswordField label="Password" value={password} onChangeText={setPassword} disabled={submit.busy} />
    <Row style={{ justifyContent: "flex-end", marginTop: -12 }}>
      <AuthLink to="/forgot-password" disabled={submit.busy}>Forgot Password?</AuthLink>
    </Row>
    <Action tone="primary" style={{ minHeight: 52 }} disabled={submit.busy} onPress={() => void submit.run(async () => {
      if (!validEmail(email) || !password || password.length > 128) throw new Error("Enter a valid email and password.");
      await auth.login(email, password); setPassword(""); // Auth-aware Router opens Dashboard only after a verified response.
    })}>{submit.busy ? "Signing in…" : "Sign In"}</Action>
    <Row style={{ justifyContent: "center", flexWrap: "wrap" }}>
      <Label muted size={13}>New here?</Label>
      <AuthLink to="/register" disabled={submit.busy}>Create Account</AuthLink>
    </Row>
  </AuthFrame>;
}
