import React, { useRef, useState, type PropsWithChildren } from "react";
import { ActivityIndicator, Image, KeyboardAvoidingView, Platform, Pressable, ScrollView, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { router, type Href } from "expo-router";
import { useTheme } from "../../contexts/ThemeContext";
import { Field, Icon, Label, Row, SectionCard } from "../common/UI";
import { AuthBackground } from "./AuthBackground";
export function AuthFrame({ title, description, children }: PropsWithChildren<{ title: string; description?: string }>) {
  const { colors } = useTheme();
  return <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}><AuthBackground /><KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : "height"}>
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
export function AuthTextAction({ children, onPress, link = false, disabled = false }: PropsWithChildren<{
  onPress: () => void;
  link?: boolean;
  disabled?: boolean;
}>) {
  const { colors } = useTheme();
  return <Pressable
    accessibilityRole={link ? "link" : "button"}
    disabled={disabled}
    onPress={onPress}
    style={({ pressed }) => ({ minHeight: 44, justifyContent: "center", alignSelf: "center", paddingHorizontal: 6, opacity: disabled || pressed ? 0.6 : 1 })}
  >
    <Label bold size={13} color={colors.cyan} style={{ textAlign: "center" }}>{children}</Label>
  </Pressable>;
}

export function AuthLink({ to, children, disabled }: PropsWithChildren<{ to: Href; disabled?: boolean }>) {
  return <AuthTextAction link disabled={disabled} onPress={() => router.push(to)}>{children}</AuthTextAction>;
}

export function PasswordField({ label, value, onChangeText, disabled }: { label: string; value: string; onChangeText(value: string): void; disabled?: boolean }) {
  const [visible, setVisible] = useState(false);
  const { colors } = useTheme();
  return <Field
    label={label} value={value} onChangeText={onChangeText} secureTextEntry={!visible}
    editable={!disabled} maxLength={128} autoCapitalize="none" autoCorrect={false}
    autoComplete={label === "Password" ? "current-password" : "new-password"} style={{ minHeight: 50 }}
    accessory={<Pressable
      accessibilityRole="button"
      accessibilityLabel={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
      accessibilityState={{ disabled: !!disabled }}
      disabled={disabled}
      onPress={() => setVisible(previous => !previous)}
      style={({ pressed }) => ({
        position: "absolute", top: 0, right: 0, bottom: 0, width: 48,
        alignItems: "center", justifyContent: "center", opacity: disabled || pressed ? 0.55 : 1,
      })}
    ><Icon name={visible ? "eye-off-outline" : "eye-outline"} color={colors.muted} /></Pressable>}
  />;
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
