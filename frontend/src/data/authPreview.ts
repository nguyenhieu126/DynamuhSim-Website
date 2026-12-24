export const passwordRules = [
  ["8+ characters", /.{8,}/],
  ["Chữ hoa và chữ thường", /(?=.*[a-z])(?=.*[A-Z])/],
  ["Ít nhất 1 chữ số", /[0-9]/],
  ["Ký tự đặc biệt", /[^a-zA-Z0-9\s]/],
] as const;
export const validPassword = (value: string) => passwordRules.every(([, rule]) => rule.test(value));
export const validEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
export const validOtp = (value: string) => /^\d{6}$/.test(value);
