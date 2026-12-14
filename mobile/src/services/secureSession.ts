import { serviceOrigin } from "./serviceConfig";
import Constants from "expo-constants";
import * as SecureStore from "expo-secure-store";
import AsyncStorage from "@react-native-async-storage/async-storage";
import type { SessionCredential } from "../types/auth";
const key = "pbl6.native-session.v1", signedOut = "pbl6-mobile-signed-out";
let writes: Promise<void> = Promise.resolve();
function write(task: () => Promise<void>) {
  const result = writes.then(task);
  writes = result.catch(() => {});
  return result;
}
export const secureSession = {
  async load(): Promise<SessionCredential | null> {
    await writes;
    if (await AsyncStorage.getItem(signedOut) === "true") return null;
    const value = await SecureStore.getItemAsync(key);
    if (!value) return null;
    try { return JSON.parse(value); } catch { await this.clear(); return null; }
  },
  save(value: SessionCredential) {
    return write(async () => {
      await SecureStore.setItemAsync(key, JSON.stringify(value), { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY });
      await AsyncStorage.removeItem(signedOut);
    });
  },
  clear() {
    return write(async () => {
      // Non-secret tombstone prevents auto-restore if deletion fails offline.
      await AsyncStorage.setItem(signedOut, "true");
      await SecureStore.deleteItemAsync(key);
    });
  },
};
export async function loadBackendUrl(): Promise<string> {
  return serviceOrigin(
    process.env.EXPO_PUBLIC_API_BASE_URL,
    __DEV__,
    Constants.expoConfig?.hostUri,
    process.env.EXPO_PUBLIC_LAN_WEB_PORT,
  );
}
