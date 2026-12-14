import React, { createContext, useContext, useState, useEffect, type PropsWithChildren } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { useAuth } from "./AuthContext";
import { defaultSettings, type LocalSettings } from "../data/settings";
import { validateSettings } from "../services/settings";
import { api } from "../services/apiClient";
import { liveSnapshot } from "../services/providers";
import type { Snapshot, StopResult } from "../types/robot";

function useRobotValue() {
  const auth = useAuth();
  const userId = auth.user?.id;
  const canEdit = auth.can("edit_settings");
  const [settings, setSettings] = useState(defaultSettings);
  const [notice, setNotice] = useState("");
  const [reading, setReading] = useState<{ userId: string; snapshot: Snapshot | null; message: string } | null>(null);
  const snapshot = userId && reading?.userId === userId ? reading.snapshot : null;
  const connection = userId && reading?.userId === userId ? reading.message : "Connecting to robot backend…";
  const canStop = auth.can("emergency_stop") && !!snapshot?.bridge?.connected;

  useEffect(() => {
    setReading(null);
    if (!userId) return;
    const lifetime = new AbortController();
    let next: ReturnType<typeof setTimeout> | undefined;
    async function poll(id: string) {
      const request = new AbortController();
      const cancel = () => request.abort();
      lifetime.signal.addEventListener("abort", cancel);
      const timeout = setTimeout(cancel, 4000);
      try {
        const payload = await api.request<Snapshot>("/api/robot/telemetry", { authenticated: true, signal: request.signal });
        const current = liveSnapshot(payload);
        if (!lifetime.signal.aborted) setReading({
          userId: id, snapshot: current,
          message: !current ? (payload.source === "unavailable" ? payload.bridge?.error : null) ?? "Live robot data unavailable." : current.status.hardwareConnected ? "" : "Robot hardware unavailable.",
        });
      } catch {
        if (!lifetime.signal.aborted) setReading({ userId: id, snapshot: null, message: "Robot backend unavailable." });
      } finally {
        clearTimeout(timeout);
        lifetime.signal.removeEventListener("abort", cancel);
        if (!lifetime.signal.aborted) next = setTimeout(() => void poll(id), 1500);
      }
    }
    void poll(userId);
    return () => { lifetime.abort(); clearTimeout(next); };
  }, [userId, auth.baseUrl]);

  const stop = async () => {
    if (!canStop) return;
    try {
      const result = await api.request<StopResult>("/api/control/stop", { authenticated: true, method: "POST" });
      setNotice(result.simulated ? "Physical STOP unconfirmed." : result.message);
    } catch {
      setNotice("Physical STOP unconfirmed. Use the physical emergency stop.");
    }
  };
  useEffect(() => {
    let active = true;
    AsyncStorage.getItem("pbl6-mobile-settings")
      .then((v) => {
        if (!v) return;
        try {
          const parsed = JSON.parse(v);
          const merged = { ...defaultSettings, ...parsed };
          if (active && !validateSettings(merged, __DEV__)) setSettings(merged);
        } catch {}
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);
  const saveSettings = async (s: LocalSettings) => {
    if (!canEdit) { setNotice("Only Administrators can change system settings."); return false; }
    const error = validateSettings(s, __DEV__);
    if (error) {
      setNotice(error);
      return false;
    }
    try {
      await AsyncStorage.setItem("pbl6-mobile-settings", JSON.stringify(s));
      setSettings(s);
      setNotice(
        "Saved on this device only. No backend or hardware configuration changed.",
      );
      return true;
    } catch {
      setNotice("Device storage is unavailable. Settings were not saved.");
      return false;
    }
  };
  return { snapshot, connection, stop, canStop, settings, saveSettings, notice, setNotice };
}
type RobotValue = ReturnType<typeof useRobotValue>;
const Context = createContext<RobotValue | null>(null);
export function RobotProvider({ children }: PropsWithChildren) {
  return (
    <Context.Provider value={useRobotValue()}>{children}</Context.Provider>
  );
}
export function useRobot() {
  const v = useContext(Context);
  if (!v) throw new Error("RobotProvider missing");
  return v;
}
