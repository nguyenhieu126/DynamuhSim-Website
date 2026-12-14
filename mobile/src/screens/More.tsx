import React from "react";
import { router } from "expo-router";
import { Screen } from "../components/common/AppShell";
import {
  Action,
  Label,
  SectionCard,
} from "../components/common/UI";
import { useAuth } from "../contexts/AuthContext";
export default function More() {
  const auth = useAuth();
  return (
    <Screen title="More" subtitle="PBL6 · Robot Control & Monitoring">
      <Action icon="person-circle-outline" onPress={() => router.push("/profile")}>My Account</Action>
      {auth.isAdmin && <Action icon="people-outline" onPress={() => router.push("/manage-users")}>Manage Users</Action>}
      <Action icon="pulse-outline" onPress={() => router.push("/sensors")}>
        Sensors & Telemetry
      </Action>
      <Action icon="settings-outline" onPress={() => router.push("/settings")}>
        Settings
      </Action>
      <SectionCard title="About PBL6">
        <Label size={13}>Mecanum Robotics Console · v1.0.0</Label>
        <Label muted size={12}>
          PBL6 Robot Control & Monitoring
        </Label>
      </SectionCard>
    </Screen>
  );
}
