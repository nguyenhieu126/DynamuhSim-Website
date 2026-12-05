import React, { useRef, useState, type PropsWithChildren } from "react";
import { ActivityIndicator, Image, KeyboardAvoidingView, Platform, ScrollView, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { router, type Href } from "expo-router";
import { useTheme } from "../../contexts/ThemeContext";
import { Action, Field, Label, Row, SectionCard } from "../common/UI";
export function AuthFrame({ title, description, children }: PropsWithChildren<{ title: string; description?: string }>) {
  const { colors } = useTheme();
  return <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}><KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : "height"}>
    <ScrollView keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag" contentContainerStyle={{ flexGrow: 1, justifyContent: "center", padding: 20 }}>
      <View style={{ width: "100%", maxWidth: 520, alignSelf: "center", gap: 18 }}>
        <Row style={{ justifyContent: "center" }}><Image source={require("../../../assets/pbl6-logo.png")} style={{ width: 56, height: 56 }} resizeMode="contain" accessibilityLabel="PBL6 logo" /><View><Label size={24} bold>PBL6</Label><Label muted size={12}>Robot Control & Monitoring</Label></View></Row>
        <SectionCard><Label size={28} bold accessibilityRole="header">{title}</Label>{description && <Label muted style={{ marginTop: 6, marginBottom: 20 }}>{description}</Label>}<View style={{ gap: 12, marginTop: description ? 0 : 18 }}>{children}</View></SectionCard>
      </View>
    </ScrollView>
  </KeyboardAvoidingView></SafeAreaView>;
}
export function Feedback({ children, error = false }: PropsWithChildren<{ error?: boolean }>) {
  const { colors } = useTheme();
  return children ? <Label accessibilityRole={error ? "alert" : undefined} accessibilityLiveRegion="polite" color={error ? colors.red : colors.cyan}>{children}</Label> : null;
}
export function AuthLink({ to, children }: PropsWithChildren<{ to: Href }>) { return <Action onPress={() => router.push(to)}>{children}</Action>; }
export function PasswordField({ label, value, onChangeText, disabled }: { label: string; value: string; onChangeText(value: string): void; disabled?: boolean }) {
  const [visible, setVisible] = useState(false);
  return <View><Field label={label} value={value} onChangeText={onChangeText} secureTextEntry={!visible} editable={!disabled} maxLength={128} autoCapitalize="none" autoCorrect={false} autoComplete={label === "Password" ? "current-password" : "new-password"} style={{ minHeight: 50 }} />
    <Action disabled={disabled} onPress={() => setVisible(!visible)} icon={visible ? "eye-off-outline" : "eye-outline"} accessibilityLabel={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}>{visible ? "Hide password" : "Show password"}</Action></View>;
}
export function Busy({ label = "Please wait…" }: { label?: string }) { const { colors } = useTheme(); return <Row><ActivityIndicator color={colors.cyan} /><Label>{label}</Label></Row>; }
export function useSubmission() {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const pending = useRef(false);
  return { busy, error, setError, run: async (task: () => Promise<void>) => {
    if (pending.current) return;
    pending.current = true; setBusy(true); setError("");
    try { await task(); } catch (error) { setError(error instanceof Error ? error.message : "Unable to complete the request."); }
    finally { pending.current = false; setBusy(false); }
  } };
}
