import { describe, expect, it } from "vitest";
import { describeDecision } from "./socialDecision";
import type { SocialDecision } from "../types/robot";

const decision = (changes: Partial<SocialDecision> = {}): SocialDecision => ({
  action: "KEEP", trackId: null, timeToMeeting: null, conflict: null, risk: null, riskAfter: null,
  group: false, stuckSeconds: 0, escape: "", ...changes,
});

describe("describeDecision", () => {
  it("says that nobody is in the way", () => {
    expect(describeDecision(decision())).toEqual({ title: "Đi bình thường", detail: "Không có ai trên đường đi", tone: "green", stuck: false });
  });
  it("names the person, the time and the risk before and after", () => {
    const text = describeDecision(decision({ action: "RIGHT", trackId: 3, timeToMeeting: 1.84, conflict: 0.6, risk: 0.42, riskAfter: 0.05 }));
    expect(text.title).toBe("Lách sang phải");
    expect(text.detail).toBe("người #3 · gặp sau 1,8 giây nếu đi tiếp · rủi ro 42 %, còn 5 % sau khi tránh");
    expect(text.tone).toBe("amber");
  });
  it("falls back to the chance of a meeting for the other profiles", () => {
    expect(describeDecision(decision({ action: "YIELD", trackId: 3, conflict: 0.6 })).detail).toBe("người #3 · khả năng gặp 60 %");
  });
  it("puts a deadlock first and marks standing still as red", () => {
    const stepping = describeDecision(decision({ action: "SIDE_LEFT", escape: "SIDE_LEFT", stuckSeconds: 4.2 }));
    expect([stepping.title, stepping.detail, stepping.tone, stepping.stuck]).toEqual(["Dịch ngang sang trái", "không tiến được 4 giây", "amber", true]);
    expect(describeDecision(decision({ escape: "HOLD", stuckSeconds: 9 })).tone).toBe("red");
  });
  it("explains that the robot stands aside for a crowd and is not stuck", () => {
    for (const action of ["ASIDE", "STOP"]) {
      const text = describeDecision(decision({ action, escape: "ASIDE", trackId: 4, timeToMeeting: 1.2 }));
      expect([text.title, text.detail, text.tone, text.stuck]).toEqual(["Nép sang bên, chờ đoàn người đi qua", "người #4", "amber", false]);
    }
  });
  it("shows a code it does not know instead of hiding it", () => {
    expect(describeDecision(decision({ action: "NEW_CODE" })).title).toBe("NEW_CODE");
  });
});
