import { api } from "./apiClient";
import type { Verification } from "../types/auth";
export const register = (full_name: string, email: string, password: string) => api.request<Verification>("/api/auth/register", { body: { full_name: full_name.trim(), email: email.trim(), password } });
export const verifyEmail = (challenge_id: string, code: string) => api.request<{ verified: boolean }>("/api/auth/verify-email", { body: { challenge_id, code } });
export const resendVerification = (challenge_id: string) => api.request<Verification>("/api/auth/resend-verification", { body: { challenge_id } });
export const forgotPassword = (email: string) => api.request<{ message: string }>("/api/auth/forgot-password", { body: { email: email.trim() } });
export const resetPassword = (challenge_id: string, token: string, password: string) => api.request<{ reset: boolean }>("/api/auth/reset-password", { body: { challenge_id, token, password } });
