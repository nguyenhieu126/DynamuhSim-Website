export class ApiError extends Error {
  constructor(message: string, readonly kind: "http" | "network" | "timeout" | "cancelled" | "configuration", readonly status = 0, readonly retryAfter = 0) { super(message); }
}
type Options = { body?: unknown; signal?: AbortSignal; authenticated?: boolean; credential?: string; method?: string; timeout?: number; control?: { session: string; csrf: string } };
export class ApiClient {
  baseUrl = "";
  private token: string | null = null;
  private epoch = 0;
  onUnauthorized: (() => void) | null = null;
  constructor(private transport: typeof fetch = fetch, private timeout = 20000) {}
  configure(baseUrl: string) { this.baseUrl = baseUrl; this.setToken(null); }
  setToken(token: string | null) { this.token = token; this.epoch++; }
  getToken() { return this.token; }
  async request<T>(path: string, options: Options = {}): Promise<T> {
    if (!this.baseUrl) throw new ApiError("The service is temporarily unavailable. Please try again later.", "configuration");
    if (!path.startsWith("/api/") || path.includes("#") || path.includes("://")) throw new ApiError("Invalid API path.", "configuration");
    const credential = options.credential ?? (options.authenticated ? this.token : null);
    if (options.authenticated && !credential) throw new ApiError("Sign in is required.", "http", 401);
    const epoch = this.epoch;
    const abort = new AbortController();
    let timedOut = false;
    const cancel = () => abort.abort();
    if (options.signal?.aborted) abort.abort();
    options.signal?.addEventListener("abort", cancel);
    const timer = setTimeout(() => { timedOut = true; abort.abort(); }, options.timeout ?? this.timeout);
    try {
      const response = await this.transport(this.baseUrl + path, {
        method: options.method ?? (options.body === undefined ? "GET" : "POST"),
        credentials: "omit", redirect: "error", signal: abort.signal,
        headers: { Accept: "application/json", "X-PBL6-Client": "native", ...(options.control ? { "X-PBL6-Control-Session": options.control.session, "X-CSRF-Token": options.control.csrf } : {}), ...(credential ? { Authorization: `Bearer ${credential}` } : {}), ...(options.body === undefined ? {} : { "Content-Type": "application/json" }) },
        ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
      });
      const data = response.status === 204 ? null : await response.json().catch(() => null);
      if (!response.ok) {
        if (response.status === 401 && options.authenticated && epoch === this.epoch) this.onUnauthorized?.();
        const detail = response.status === 403 ? "You do not have permission to perform this action." : typeof data?.detail === "string" ? data.detail : "Unable to complete the request. Please retry.";
        throw new ApiError(detail, "http", response.status, Number(response.headers.get("retry-after")) || 0);
      }
      return data as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      if (timedOut) throw new ApiError("The backend took too long to respond. Please retry.", "timeout");
      if (abort.signal.aborted) throw new ApiError("Request cancelled.", "cancelled");
      throw new ApiError("Unable to reach the PBL6 server. Check your Wi-Fi connection and try again.", "network");
    } finally { clearTimeout(timer); options.signal?.removeEventListener("abort", cancel); }
  }
}
export const api = new ApiClient();
