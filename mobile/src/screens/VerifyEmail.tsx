import React, { useEffect, useState } from "react";
import { router, useLocalSearchParams } from "expo-router";
import { Action, Field, Label } from "../components/common/UI";
import { AuthFrame, AuthLink, Feedback, useSubmission } from "../components/auth/AuthUI";
import { resendVerification, verifyEmail } from "../services/authService";
import { validChallenge, validOtp } from "../services/authValidation";
import { clearPendingLink, getPendingLink } from "../services/authLinks";
import { ApiError } from "../services/apiClient";
export default function VerifyEmail() {
  const params = useLocalSearchParams<{ challenge_id?: string; email?: string; resend_after?: string }>();
  const [link] = useState(getPendingLink);
  const [challenge, setChallenge] = useState(params.challenge_id || (link?.kind === "verify" ? link.challenge_id : ""));
  const email = params.email || (link?.kind === "verify" ? link.email : "");
  const [code, setCode] = useState(""), [notice, setNotice] = useState("");
  const [deadline, setDeadline] = useState(() => Date.now() + Math.min(3600, Math.max(0, Number(params.resend_after) || 0)) * 1000), [now, setNow] = useState(() => Date.now());
  const remaining = Math.max(0, Math.ceil((deadline - now) / 1000)), submit = useSubmission();
  useEffect(() => { clearPendingLink(); const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  return <AuthFrame title="Verify Your Email" description="Enter the six-digit code. It expires in 5 minutes.">
    {validChallenge(challenge) ? <>
      <Label muted>Check {email || "your inbox"}, including spam.</Label>
      <Field label="Verification code" value={code} onChangeText={value => setCode(value.replace(/\D/g, "").slice(0, 6))} keyboardType="number-pad" autoComplete="sms-otp" maxLength={6} editable={!submit.busy} style={{ fontSize: 24, letterSpacing: 6, minHeight: 52 }} />
      <Feedback error>{submit.error}</Feedback><Feedback>{notice}</Feedback>
      <Action tone="primary" disabled={submit.busy} onPress={() => void submit.run(async () => {
        if (!validOtp(code)) throw new Error("Enter exactly six digits.");
        const result = await verifyEmail(challenge, code);
        if (result.verified !== true) throw new Error("Unable to verify email.");
        setCode(""); router.replace("/login");
      })}>{submit.busy ? "Please wait…" : "Verify Email"}</Action>
      <Action disabled={submit.busy || remaining > 0} onPress={() => void submit.run(async () => {
        try {
          const result = await resendVerification(challenge); setChallenge(result.challenge_id); setCode("");
          setDeadline(Date.now() + result.resend_after * 1000); setNotice("A new code has been queued. Check your inbox and spam.");
        } catch (error) { if (error instanceof ApiError && error.status === 429) setDeadline(Date.now() + (error.retryAfter || 60) * 1000); throw error; }
      })}>{remaining ? `Resend Code (${remaining}s)` : "Resend Code"}</Action>
    </> : <Feedback error>No verification request is available. Register to receive a code, or open your verification invitation.</Feedback>}
    <AuthLink to="/register">Create Account</AuthLink><AuthLink to="/login">Back to Sign In</AuthLink>
  </AuthFrame>;
}
