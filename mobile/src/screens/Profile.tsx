import React from "react";
import { Alert } from "react-native";
import { router } from "expo-router";
import { Screen } from "../components/common/AppShell";
import { Action, KeyValue, Label, SectionCard } from "../components/common/UI";
import { Feedback, useSubmission } from "../components/auth/AuthUI";
import { useAuth } from "../contexts/AuthContext";
export default function Profile() {
  const auth = useAuth(), submit = useSubmission();
  if (!auth.user) return null;
  return <Screen title="My Account" subtitle="PBL6 authenticated account">
    <SectionCard><KeyValue label="Name" value={auth.user.full_name} /><KeyValue label="Email" value={auth.user.email} /><KeyValue label="Role" value={auth.user.role} /><KeyValue label="Session" value="Verified by backend" />
      <Label muted size={12}>The profile API does not expose account status. Access is available only to verified, enabled accounts.</Label>
    </SectionCard>
    {auth.isAdmin && <Action icon="people-outline" onPress={() => router.push("/manage-users")}>Manage Users</Action>}
    <Action onPress={() => Alert.alert("Change password", "The backend currently supports password changes through an email reset link. Signing out opens password recovery.", [{ text: "Cancel", style: "cancel" }, { text: "Continue", onPress: () => void submit.run(async () => { await auth.logout(); router.replace("/forgot-password"); }) }])}>Change Password via Email</Action>
    <Feedback error>{submit.error}</Feedback>
    <Action tone="danger" disabled={submit.busy} icon="log-out-outline" onPress={() => Alert.alert("Sign out?", "Local DEMO motion will stop and this session will be revoked.", [{ text: "Cancel", style: "cancel" }, { text: "Sign Out", style: "destructive", onPress: () => void submit.run(auth.logout) }])}>Sign Out</Action>
  </Screen>;
}
