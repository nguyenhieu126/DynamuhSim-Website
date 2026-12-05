export const passwordRules = [
  ["8+ characters", /.{8,}/],
  ["Upper & lower case", /(?=.*[a-z])(?=.*[A-Z])/],
  ["At least 1 number", /[0-9]/],
  ["Special character", /[^a-zA-Z0-9\s]/],
] as const;
export const validPassword = (value: string) => passwordRules.every(([, rule]) => rule.test(value));
export const validEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
export const validOtp = (value: string) => /^\d{6}$/.test(value);
