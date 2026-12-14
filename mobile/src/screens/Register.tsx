import React, { useState } from "react";
import { router } from "expo-router";
import { Action, Field, Label, Row } from "../components/common/UI";
import { AuthFrame, AuthLink, Feedback, PasswordField, useSubmission } from "../components/auth/AuthUI";
import { register } from "../services/authService";
import { validEmail, validPassword } from "../services/authValidation";
export default function Register() {
  const [name, setName] = useState(""), [email, setEmail] = useState(""), [password, setPassword] = useState(""), [confirm, setConfirm] = useState("");
  const submit = useSubmission();
  return <AuthFrame title="Create Account" description="Create an account and verify your email.">
    <Field label="Full name" value={name} onChangeText={setName} autoComplete="name" maxLength={255} editable={!submit.busy} />
    <Field label="Email" value={email} onChangeText={setEmail} autoComplete="email" keyboardType="email-address" autoCapitalize="none" autoCorrect={false} maxLength={254} editable={!submit.busy} />
    <PasswordField label="New password" value={password} onChangeText={setPassword} disabled={submit.busy} />
    <PasswordField label="Confirm password" value={confirm} onChangeText={setConfirm} disabled={submit.busy} />
    <Label muted size={12}>8–128 characters, upper & lower case, a number and symbol.</Label>
    <Feedback error>{submit.error}</Feedback>
    <Action tone="primary" style={{ minHeight: 52 }} disabled={submit.busy} onPress={() => void submit.run(async () => {
      if (!name.trim() || name.trim().length > 255 || !validEmail(email)) throw new Error("Enter your full name and a valid email address.");
      if (!validPassword(password)) throw new Error("Use 8–128 characters, mixed case, a number and symbol.");
      if (password !== confirm) throw new Error("Passwords must match.");
      const result = await register(name, email, password); setPassword(""); setConfirm("");
      router.replace({ pathname: "/verify-email", params: { challenge_id: result.challenge_id, email: result.email, resend_after: String(result.resend_after) } });
    })}>{submit.busy ? "Creating account…" : "Create Account"}</Action>
    <Row style={{ justifyContent: "center", flexWrap: "wrap" }}>
      <Label muted size={13}>Already have an account?</Label>
      <AuthLink to="/login" disabled={submit.busy}>Sign In</AuthLink>
    </Row>
  </AuthFrame>;
}
