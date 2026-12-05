import React, { useEffect, useState, useSyncExternalStore } from "react";
import { Linking } from "react-native";
import { router } from "expo-router";
import { Action, Field, Label } from "../components/common/UI";
import { AuthFrame, AuthLink, Feedback, PasswordField, useSubmission } from "../components/auth/AuthUI";
import { clearPendingLink, getPendingLink, parseAuthLink, subscribePendingLink, type AuthLink as PendingAuthLink } from "../services/authLinks";
import { resetPassword } from "../services/authService";
import { validPassword } from "../services/authValidation";
import { useAuth } from "../contexts/AuthContext";
export default function ResetPassword() {
  const auth = useAuth(), submit = useSubmission();
  const incoming = useSyncExternalStore(subscribePendingLink, getPendingLink);
  const [manual, setLink] = useState<PendingAuthLink | null>(getPendingLink), [pasted, setPasted] = useState("");
  const link = incoming?.kind === "reset" ? incoming : manual;
  const [password, setPassword] = useState(""), [confirm, setConfirm] = useState("");
  const website = process.env.EXPO_PUBLIC_WEB_URL || "";
  useEffect(() => clearPendingLink, []);
  return <AuthFrame title="Reset Password" description="Choose a new password for your PBL6 account.">
    {link?.kind !== "reset" ? <>
      <Label muted>The email link currently opens the website. Complete the reset there, or paste the full link below. No token is saved on this device.</Label>
      <Field label="Password reset link" value={pasted} onChangeText={setPasted} secureTextEntry autoCapitalize="none" autoCorrect={false} autoComplete="off" maxLength={2048} />
      <Action onPress={() => {
        const parsed = parseAuthLink(pasted, website); setPasted("");
        if (parsed?.kind === "reset") { clearPendingLink(); setLink(parsed); submit.setError(""); }
        else submit.setError("Invalid reset link. Check EXPO_PUBLIC_WEB_URL or request a new link.");
      }}>Use Link</Action>
      {!!website && <Action onPress={() => void submit.run(async () => { const origin = new URL(website); if (origin.protocol !== "https:" && !__DEV__) throw new Error("HTTPS is required."); await Linking.openURL(origin.origin + "/forgot-password"); })}>Open website recovery</Action>}
    </> : <>
      <PasswordField label="New password" value={password} onChangeText={setPassword} disabled={submit.busy} />
      <PasswordField label="Confirm password" value={confirm} onChangeText={setConfirm} disabled={submit.busy} />
      <Action tone="primary" disabled={submit.busy} onPress={() => void submit.run(async () => {
        if (!validPassword(password)) throw new Error("Use 8–128 characters, mixed case, a number and symbol.");
        if (password !== confirm) throw new Error("Passwords must match.");
        const result = await resetPassword(link.challenge_id, link.token, password);
        if (result.reset !== true) throw new Error("Unable to reset password.");
        setPassword(""); setConfirm(""); setLink(null); clearPendingLink(); await auth.logout(); router.replace("/login");
      })}>{submit.busy ? "Saving…" : "Reset Password"}</Action>
    </>}
    <Feedback error>{submit.error}</Feedback><AuthLink to="/forgot-password">Request a new link</AuthLink><AuthLink to="/login">Back to Sign In</AuthLink>
  </AuthFrame>;
}
