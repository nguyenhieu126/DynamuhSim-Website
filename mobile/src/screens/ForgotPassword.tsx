import React, { useEffect, useState } from "react";
import { Action, Field } from "../components/common/UI";
import { AuthFrame, AuthLink, Feedback, useSubmission } from "../components/auth/AuthUI";
import { forgotPassword } from "../services/authService";
import { validEmail } from "../services/authValidation";
import { ApiError } from "../services/apiClient";
export default function ForgotPassword() {
  const [email, setEmail] = useState(""), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(0), [now, setNow] = useState(() => Date.now());
  const submit = useSubmission(), remaining = Math.max(0, Math.ceil((deadline - now) / 1000));
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  return <AuthFrame title="Forgot Password" description="Receive a password reset link by email.">
    <Field label="Email" value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" autoCorrect={false} autoComplete="email" maxLength={254} editable={!submit.busy} />
    <Feedback error>{submit.error}</Feedback><Feedback>{notice}</Feedback>
    <Action tone="primary" disabled={submit.busy || remaining > 0} onPress={() => void submit.run(async () => {
      if (!validEmail(email)) throw new Error("Enter a valid email address.");
      try { await forgotPassword(email); setDeadline(Date.now() + 60000); setNotice("If your account is eligible, you will receive a reset link. Check your inbox and spam. You can complete it on the website or paste the link in Reset Password."); }
      catch (error) { if (error instanceof ApiError && error.status === 429) setDeadline(Date.now() + (error.retryAfter || 60) * 1000); throw error; }
    })}>{submit.busy ? "Sending…" : remaining ? `Send Again (${remaining}s)` : "Send Reset Link"}</Action>
    <AuthLink to="/reset-password">Use a reset link</AuthLink><AuthLink to="/login">Back to Sign In</AuthLink>
  </AuthFrame>;
}
