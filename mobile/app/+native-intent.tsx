import { nativeIntent } from "../src/services/authLinks";
export function redirectSystemPath({ path }: { path: string; initial: boolean }) {
  return nativeIntent(path, process.env.EXPO_PUBLIC_WEB_URL || "");
}
