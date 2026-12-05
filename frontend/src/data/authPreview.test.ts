import { describe, expect, it } from "vitest";
import { validEmail, validOtp, validPassword } from "./authPreview";

describe("authentication UI validation", () => {
  it("rejects incomplete emails and accepts trimmed addresses", () => {
    for (const value of ["", "operator", "a@", "a b@example.com", "a@example"]) expect(validEmail(value)).toBe(false);
    expect(validEmail(" operator@example.com ")).toBe(true);
  });
  it("requires length, mixed case, a number and a special character", () => {
    for (const value of ["", "Ab1!", "abcdefgh1!", "ABCDEFGH1!", "Abcdefgh!", "Abcdefgh1"]) expect(validPassword(value)).toBe(false);
    expect(validPassword("Pbl6-demo!2026")).toBe(true);
  });
  it("requires exactly six numeric OTP digits", () => {
    for (const value of ["12345", "1234567", "12345a", " 123456"]) expect(validOtp(value)).toBe(false);
    expect(validOtp("012345")).toBe(true);
  });
});
