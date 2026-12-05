import React, { useEffect, useRef, useState } from "react";
import { Alert, KeyboardAvoidingView, Modal, Platform, ScrollView } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Screen } from "../components/common/AppShell";
import { Action, Badge, Field, FilterChips, ReadOnlyControls, KeyValue, Label, Row, SectionCard } from "../components/common/UI";
import { Busy, Feedback, PasswordField, useSubmission } from "../components/auth/AuthUI";
import { useAuth } from "../contexts/AuthContext";
import { useTheme } from "../contexts/ThemeContext";
import { roles, statuses, type Role, type SystemUser, type UserList } from "../types/auth";
import { createUser, editUser, listUsers, setUserEnabled, userDetails } from "../services/userService";
import { validEmail, validPassword } from "../services/authValidation";
import { ApiError } from "../services/apiClient";
type Dialog = { kind: "create" } | { kind: "edit" | "details"; user: SystemUser };
const date = (value: string | null) => value ? new Date(value).toLocaleString() : "Never";
function AccountDialog({ state, ownId, onClose, onSaved }: { state: Dialog; ownId: string; onClose(): void; onSaved(user: SystemUser): void }) {
  const existing = state.kind !== "create" ? state.user : null;
  const [record, setRecord] = useState(existing), [name, setName] = useState(existing?.full_name || ""), [email, setEmail] = useState(existing?.email || "");
  const [role, setRole] = useState<Role>(existing?.role || "VIEWER"), [password, setPassword] = useState("");
  const submit = useSubmission(), { colors } = useTheme();
  useEffect(() => {
    if (state.kind !== "details") return;
    const abort = new AbortController();
    void userDetails(state.user.id, abort.signal).then(value => { if (!abort.signal.aborted) setRecord(value); }).catch(error => { if (!abort.signal.aborted) submit.setError(error.message); });
    return () => abort.abort();
    // The modal is keyed by selected account; the error setter is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state]);
  const save = () => void submit.run(async () => {
    if (!name.trim() || name.trim().length > 255 || !validEmail(email)) throw new Error("Enter a full name and valid email address.");
    let saved: SystemUser;
    if (state.kind === "create") {
      if (!validPassword(password)) throw new Error("Use 8–128 characters, mixed case, a number and symbol.");
      saved = (await createUser({ full_name: name.trim(), email: email.trim(), role, password })).user;
      setPassword("");
    } else if (existing) saved = await editUser(existing.id, name.trim(), role);
    else return;
    onSaved(saved);
  });
  return <Modal visible animationType="slide" onRequestClose={() => { if (!submit.busy) onClose(); }}>
    <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}><KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : "height"}>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 20, gap: 16 }}>
        <Label size={24} bold accessibilityRole="header">{state.kind === "create" ? "Create User" : state.kind === "details" ? "User Details" : "Edit User / Change Role"}</Label>
        {state.kind === "details" && record ? <SectionCard>{[
          ["Name", record.full_name], ["Email", record.email], ["Role", record.role], ["Status", record.status], ["Email verification", record.email_verified_at ? "Verified" : "Unverified"], ["Last login", date(record.last_login_at)], ["Created", date(record.created_at)], ["Updated", date(record.updated_at)],
        ].map(([label, value]) => <KeyValue key={label} label={label} value={value} />)}</SectionCard> : <>
          <Field label="Full name" value={name} onChangeText={setName} editable={!submit.busy} maxLength={255} autoComplete="name" />
          <Field label="Email" value={email} onChangeText={setEmail} editable={state.kind === "create" && !submit.busy} keyboardType="email-address" autoCapitalize="none" autoCorrect={false} maxLength={254} />
          <Label>Role</Label><ReadOnlyControls value={submit.busy || existing?.id === ownId}><FilterChips options={[...roles]} value={role} onChange={value => setRole(value as Role)} /></ReadOnlyControls>
          {existing?.id === ownId && <Label muted>Your own Admin role cannot be removed.</Label>}
          {state.kind === "create" && <><PasswordField label="Initial password" value={password} onChangeText={setPassword} disabled={submit.busy} /><Label muted>The account stays pending until the recipient verifies their email.</Label></>}
          <Action tone="primary" disabled={submit.busy} onPress={() => {
            if (existing && role !== existing.role) Alert.alert("Change role?", "This revokes the user's existing sessions.", [{ text: "Cancel", style: "cancel" }, { text: "Change Role", onPress: save }]);
            else save();
          }}>{submit.busy ? "Saving…" : state.kind === "create" ? "Create User" : "Save Changes"}</Action>
        </>}
        <Feedback error>{submit.error}</Feedback><Action disabled={submit.busy} onPress={onClose}>Close</Action>
      </ScrollView>
    </KeyboardAvoidingView></SafeAreaView>
  </Modal>;
}
export default function ManageUsers() {
  const auth = useAuth(), submission = useSubmission();
  const [data, setData] = useState<UserList | null>(null), [query, setQuery] = useState(""), [q, setQ] = useState("");
  const [role, setRole] = useState(""), [status, setStatus] = useState(""), [page, setPage] = useState(1), [reload, setReload] = useState(0);
  const [settled, setSettled] = useState(""), [requestError, setRequestError] = useState(""), [notice, setNotice] = useState("");
  const requestKey = JSON.stringify([q, role, status, page, reload]);
  const loading = settled !== requestKey, error = loading ? "" : requestError;
  const [dialog, setDialog] = useState<Dialog | null>(null), request = useRef<AbortController | null>(null);
  useEffect(() => { const timer = setTimeout(() => { setQ(query.trim()); setPage(1); }, 200); return () => clearTimeout(timer); }, [query]);
  useEffect(() => {
    if (!auth.isAdmin) return;
    const abort = new AbortController(); request.current = abort;
    void listUsers({ q, role, status, page }, abort.signal).then(result => {
      if (abort.signal.aborted) return;
      setRequestError("");
      const last = Math.max(1, Math.ceil(result.total / result.page_size));
      if (page > last) setPage(last); else setData(result);
    }).catch(error => {
      if (abort.signal.aborted) return;
      if (error instanceof ApiError && [401, 403].includes(error.status)) setData(null);
      setRequestError(error.message);
    }).finally(() => { if (!abort.signal.aborted) setSettled(requestKey); });
    return () => abort.abort();
  }, [auth.isAdmin, q, role, status, page, requestKey]);
  const saved = (record: SystemUser) => {
    request.current?.abort();
    setData(value => value ? { ...value, items: value.items.map(account => account.id === record.id ? record : account) } : value);
    setDialog(null); setNotice(record.status === "PENDING" ? "Saved. Email verification is required before sign-in." : "User updated."); setReload(value => value + 1);
  };
  if (!auth.isAdmin || !auth.user) return <Screen title="Access denied"><Feedback error>Only Administrators can manage users.</Feedback></Screen>;
  const pages = Math.max(1, Math.ceil((data?.total || 0) / 10));
  return <Screen title="Manage Users" subtitle="Real accounts · Shared with the website">
    <Action tone="primary" icon="person-add-outline" onPress={() => setDialog({ kind: "create" })}>Add User</Action>
    <Feedback>{notice}</Feedback><Feedback error>{error || submission.error}</Feedback>
    {data && <SectionCard><Row style={{ flexWrap: "wrap" }}><Badge>Total {data.summary.total}</Badge><Badge tone="green">Active {data.summary.active}</Badge><Badge>Pending {data.summary.pending}</Badge><Badge tone="red">Disabled {data.summary.disabled}</Badge></Row></SectionCard>}
    <Field label="Search users" value={query} onChangeText={setQuery} placeholder="Name or email" autoCorrect={false} maxLength={254} />
    <Label>Role filter</Label><FilterChips options={["All roles", ...roles]} value={role || "All roles"} onChange={value => { setRole(value === "All roles" ? "" : value); setPage(1); }} />
    <Label>Status filter</Label><FilterChips options={["All statuses", ...statuses]} value={status || "All statuses"} onChange={value => { setStatus(value === "All statuses" ? "" : value); setPage(1); }} />
    <Action disabled={loading} icon="refresh-outline" onPress={() => setReload(value => value + 1)}>{error ? "Retry" : "Refresh users"}</Action>
    {loading && <Busy label={data ? "Updating users…" : "Loading users…"} />}
    {!loading && data?.items.length === 0 && <Label muted>No matching users. Adjust filters or add an account.</Label>}
    {data?.items.map(account => <SectionCard key={account.id}>
      <Label size={18} bold>{account.full_name}</Label><Label muted selectable>{account.email}</Label>
      <Row style={{ marginVertical: 12, flexWrap: "wrap" }}><Badge>{account.role}</Badge><Badge tone={account.status === "ACTIVE" ? "green" : account.status === "DISABLED" ? "red" : "purple"}>{account.status}</Badge></Row>
      <Row style={{ flexWrap: "wrap" }}>
        <Action accessibilityLabel={`View details for ${account.full_name}`} onPress={() => setDialog({ kind: "details", user: account })}>Details</Action>
        <Action accessibilityLabel={`Edit ${account.full_name}`} onPress={() => setDialog({ kind: "edit", user: account })}>Edit / Role</Action>
        <Action tone={account.status === "DISABLED" ? "neutral" : "danger"} disabled={account.id === auth.user?.id || submission.busy} onPress={() => Alert.alert(`${account.status === "DISABLED" ? "Enable" : "Disable"} account?`, "Verification is still required. Disabling revokes all existing sessions.", [{ text: "Cancel", style: "cancel" }, { text: "Confirm", onPress: () => void submission.run(async () => { saved(await setUserEnabled(account.id, account.status === "DISABLED")); }) }])}>{account.status === "DISABLED" ? "Enable" : "Disable"}</Action>
      </Row>
    </SectionCard>)}
    {data && <Row style={{ justifyContent: "space-between", flexWrap: "wrap" }}><Action disabled={page <= 1 || loading} onPress={() => setPage(page - 1)}>Previous</Action><Label>Page {page} of {pages}</Label><Action disabled={page >= pages || loading} onPress={() => setPage(page + 1)}>Next</Action></Row>}
    {dialog && <AccountDialog state={dialog} ownId={auth.user.id} onClose={() => setDialog(null)} onSaved={saved} />}
  </Screen>;
}
