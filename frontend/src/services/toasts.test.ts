import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearToasts, currentToasts, dismissToast, showToast, showToastOnce } from "./toasts";

beforeEach(() => { vi.useFakeTimers(); clearToasts(); });
afterEach(() => vi.useRealTimers());
const titles = () => currentToasts().map(toast => toast.title);

it("replaces an older message about the same subject and never stacks more than three", () => {
  showToast({ key: "control", tone: "warning", title: "Connection dropped" });
  showToast({ key: "control", tone: "success", title: "Control restored" });
  expect(titles()).toEqual(["Control restored"]);
  for (const key of ["a", "b", "c"]) showToast({ key, tone: "info", title: key });
  expect(titles()).toEqual(["c", "b", "a"]);
});

it("does not repeat an event the page already announced, even after it was closed", () => {
  showToast({ key: "navigation", tone: "success", title: "Robot reached the goal" });
  dismissToast("navigation");
  vi.advanceTimersByTime(3000);
  showToastOnce({ key: "navigation", tone: "success", title: "Server says: goal reached" });
  expect(titles()).toEqual([]);
  vi.advanceTimersByTime(20000);
  showToastOnce({ key: "navigation", tone: "success", title: "Next goal reached" });
  expect(titles()).toEqual(["Next goal reached"]);
});
