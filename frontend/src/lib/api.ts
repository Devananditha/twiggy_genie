import type {
  AuthResponse,
  CartPayload,
  ChatResponse,
  DishSummary,
  LocalityOption,
  OrderPayload,
  OrderStatusEvent,
  PreviewPayload,
  ProfileResponse,
  ToolTraceEntry,
  UsualOrderSuggestion,
} from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const TOKEN_STORAGE_KEY = "twiggy_genie_token";

// Keep token strictly in memory + sessionStorage (never URL query params).
let memoryToken: string | null = null;

export function getStoredToken(): string | null {
  if (memoryToken) return memoryToken;
  if (typeof window !== "undefined") {
    try {
      const saved = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
      if (saved) {
        memoryToken = saved;
        return saved;
      }
    } catch {
      // sessionStorage may be blocked in strict privacy contexts.
    }
  }
  return null;
}

export function setStoredToken(token: string | null): void {
  memoryToken = token;
  if (typeof window !== "undefined") {
    try {
      if (token) {
        window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
      } else {
        window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      }
    } catch {
      // Ignore storage errors and continue with in-memory token.
    }
  }
}

async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  tokenOverride?: string | null
): Promise<T> {
  const token = tokenOverride !== undefined ? tokenOverride : getStoredToken();
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });
  const text = await resp.text();
  let data: unknown = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!resp.ok) {
    const errObj = data as { detail?: string; message?: string };
    const message =
      (typeof errObj?.message === "string" && errObj.message) ||
      (typeof errObj?.detail === "string" && errObj.detail) ||
      `Request failed (${resp.status})`;
    const err = new Error(message) as Error & { status?: number; payload?: unknown };
    err.status = resp.status;
    err.payload = data;
    throw err;
  }
  return data as T;
}

export async function fetchLocalities(): Promise<Record<string, LocalityOption[]>> {
  const res = await apiFetch<{ cities: Record<string, LocalityOption[]> }>(
    "/api/meta/localities",
    { method: "GET" },
    null
  );
  return res.cities;
}

export async function issueEvalToken(input: {
  diet: string;
  allergens: string[];
  city: string;
  budget: number;
}): Promise<AuthResponse> {
  return apiFetch<AuthResponse>(
    "/api/eval/token",
    { method: "POST", body: JSON.stringify(input) },
    null
  );
}

export async function signup(input: {
  email: string;
  password: string;
  name: string;
  city: string;
  locality: string;
  diet: string;
  allergens: string[];
  budget: number;
}): Promise<AuthResponse> {
  return apiFetch<AuthResponse>(
    "/api/auth/signup",
    { method: "POST", body: JSON.stringify(input) },
    null
  );
}

export async function login(email: string, password: string): Promise<AuthResponse> {
  return apiFetch<AuthResponse>(
    "/api/auth/login",
    { method: "POST", body: JSON.stringify({ email, password }) },
    null
  );
}

export async function logout(): Promise<void> {
  const token = getStoredToken();
  if (!token) return;
  try {
    await apiFetch<{ ok: boolean }>("/api/auth/logout", { method: "POST" }, token);
  } finally {
    setStoredToken(null);
  }
}

export async function getProfile(): Promise<ProfileResponse> {
  return apiFetch<ProfileResponse>("/api/profile");
}

export async function updateProfile(input: {
  name?: string;
  city?: string;
  locality?: string;
  address?: string;
  diet?: string;
  allergens?: string[];
  budget?: number;
}): Promise<ProfileResponse> {
  return apiFetch<ProfileResponse>("/api/profile", {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

export async function searchDishes(params: {
  query?: string;
  cuisine?: string;
  max_price?: number;
  max_spice?: number;
  sort_by?: "rating" | "price" | "eta";
  limit?: number;
}): Promise<{ dishes: DishSummary[]; safety_note: string }> {
  const qs = new URLSearchParams();
  if (params.query) qs.set("query", params.query);
  if (params.cuisine) qs.set("cuisine", params.cuisine);
  if (params.max_price) qs.set("max_price", String(params.max_price));
  if (params.max_spice !== undefined) qs.set("max_spice", String(params.max_spice));
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  if (params.limit) qs.set("limit", String(params.limit));
  return apiFetch(`/api/commerce/dishes?${qs.toString()}`);
}

export async function getCart(): Promise<CartPayload> {
  return apiFetch<CartPayload>("/api/commerce/cart");
}

export async function addCartItem(input: {
  dish_id: string;
  quantity?: number;
  replace_cart?: boolean;
  idempotency_key?: string;
}): Promise<CartPayload> {
  return apiFetch<CartPayload>("/api/commerce/cart/items", {
    method: "POST",
    body: JSON.stringify({
      dish_id: input.dish_id,
      quantity: input.quantity ?? 1,
      replace_cart: Boolean(input.replace_cart),
      idempotency_key: input.idempotency_key ?? null,
    }),
  });
}

export async function updateCartItem(
  dish_id: string,
  quantity: number
): Promise<CartPayload> {
  return apiFetch<CartPayload>(`/api/commerce/cart/items/${encodeURIComponent(dish_id)}`, {
    method: "PATCH",
    body: JSON.stringify({ quantity }),
  });
}

export async function previewOrder(): Promise<PreviewPayload> {
  return apiFetch<PreviewPayload>("/api/commerce/orders/preview", {
    method: "POST",
  });
}

export async function confirmOrder(input: {
  confirmation_id: string;
  confirm_high_value: boolean;
}): Promise<{ ok: boolean; order?: OrderPayload; error_code?: string; message?: string }> {
  return apiFetch("/api/orders/confirm", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function confirmChatOrder(input: {
  session_id: string;
  confirmation_id: string;
  confirm_high_value: boolean;
}): Promise<{ ok: boolean; order?: OrderPayload; error_code?: string; message?: string }> {
  return apiFetch("/api/chat/confirm", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function listOrders(): Promise<{
  ok: boolean;
  count: number;
  orders: OrderPayload[];
  usual_order: UsualOrderSuggestion | null;
}> {
  return apiFetch("/api/commerce/orders");
}

export async function cancelOrder(
  order_id: string
): Promise<{ ok: boolean; order?: OrderPayload; message?: string }> {
  return apiFetch(`/api/commerce/orders/${encodeURIComponent(order_id)}/cancel`, {
    method: "POST",
  });
}

function parseSseFrames(
  chunkBuffer: string,
  onEvent: (eventName: string, dataText: string) => void
): string {
  const parts = chunkBuffer.split("\n\n");
  const remainder = parts.pop() ?? "";
  for (const frame of parts) {
    if (!frame.trim()) continue;
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of frame.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length > 0) {
      onEvent(eventName, dataLines.join("\n"));
    }
  }
  return remainder;
}

/**
 * Stream POST /api/chat/stream via fetch + ReadableStream so the Bearer token
 * stays strictly in the Authorization header (never in URL query params).
 */
export async function streamChatTurn(input: {
  message: string;
  session_id: string | null;
  onTool: (tool: ToolTraceEntry) => void;
  signal?: AbortSignal;
}): Promise<ChatResponse> {
  const token = getStoredToken();
  if (!token) throw new Error("Please sign in first.");
  const resp = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({
      message: input.message,
      session_id: input.session_id,
      input_mode: "text",
    }),
    signal: input.signal,
  });

  if (!resp.ok || !resp.body) {
    const errText = await resp.text();
    throw new Error(errText || `Chat stream failed (${resp.status})`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResponse: ChatResponse | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = parseSseFrames(buffer, (eventName, dataText) => {
      if (eventName === "tool") {
        try {
          input.onTool(JSON.parse(dataText) as ToolTraceEntry);
        } catch {
          // Ignore malformed tool frames.
        }
      } else if (eventName === "final") {
        finalResponse = JSON.parse(dataText) as ChatResponse;
      }
    });
  }
  if (!finalResponse) {
    throw new Error("Stream ended before receiving assistant reply.");
  }
  return finalResponse;
}

/**
 * Subscribe to GET /api/orders/{order_id}/stream via fetch + ReadableStream
 * (never EventSource with query-param tokens).
 */
export async function streamOrderStatus(input: {
  order_id: string;
  onStatus: (evt: OrderStatusEvent) => void;
  signal: AbortSignal;
}): Promise<void> {
  const token = getStoredToken();
  if (!token) return;
  const resp = await fetch(
    `${API_BASE}/api/orders/${encodeURIComponent(input.order_id)}/stream?max_events=60&poll_seconds=2`,
    {
      method: "GET",
      headers: {
        Accept: "text/event-stream",
        Authorization: `Bearer ${token}`,
      },
      signal: input.signal,
    }
  );
  if (!resp.ok || !resp.body) return;
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    buffer = parseSseFrames(buffer, (eventName, dataText) => {
      if (eventName === "status") {
        try {
          input.onStatus(JSON.parse(dataText) as OrderStatusEvent);
        } catch {
          // Ignore malformed status frames.
        }
      }
    });
  }
}
