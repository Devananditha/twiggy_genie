"use client";

import React, { useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Clock,
  Flame,
  History,
  Send,
  ShieldCheck,
  Sparkles,
  Wrench,
} from "lucide-react";
import type {
  ChatMessageItem,
  OrderPayload,
  ToolTraceEntry,
  UsualOrderSuggestion,
} from "@/lib/types";
import { streamChatTurn } from "@/lib/api";
import { SafeMessage } from "./SafeMessage";

interface ChatPanelProps {
  isAuthenticated: boolean;
  sessionId: string | null;
  usualOrder: UsualOrderSuggestion | null;
  onSessionUpdate: (sessionId: string, pendingConfirmationId: string | null, highValueStage: number) => void;
  onTurnComplete: (order: OrderPayload | null) => void;
  onOrderUsual: (usual: UsualOrderSuggestion) => Promise<void>;
  onSwitchToManual: () => void;
}

function extractRecommendedDishes(trace: ToolTraceEntry[]): ChatMessageItem["recommended_dishes"] {
  const out: NonNullable<ChatMessageItem["recommended_dishes"]> = [];
  const seen = new Set<string>();
  for (const t of trace) {
    if (t.tool_name === "search_dishes" && Array.isArray(t.result?.dishes)) {
      for (const raw of t.result.dishes.slice(0, 3)) {
        const d = raw as Record<string, unknown>;
        const id = String(d.dish_id || "");
        if (!id || seen.has(id)) continue;
        seen.add(id);
        out.push({
          dish_id: id,
          name: String(d.name || id),
          restaurant_name: d.restaurant_name ? String(d.restaurant_name) : undefined,
          price: Number(d.price || 0),
          eta_minutes: Number(d.eta_minutes || 0),
          spice_level: Number(d.spice_level || 0),
          safety_note: String(d.safety_note || "no listed allergens excluded"),
        });
      }
    }
  }
  return out;
}

function ToolTracePill({ entry }: { entry: ToolTraceEntry }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-lg border border-stone-200 bg-stone-50 text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left font-medium text-slate-700 hover:bg-stone-100"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
        )}
        <Wrench className="h-3 w-3 text-twiggy-600" />
        <span className="font-mono">{entry.tool_name}</span>
        <span
          className={`ml-auto rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
            entry.ok
              ? "bg-emerald-100 text-emerald-700"
              : "bg-rose-100 text-rose-700"
          }`}
        >
          {entry.ok ? "ok" : "blocked"}
        </span>
      </button>
      {open && (
        <div className="space-y-1.5 border-t border-stone-200 bg-white p-2.5 font-mono text-[11px] text-slate-700">
          <div>
            <span className="font-semibold text-slate-500">args: </span>
            <pre className="mt-0.5 overflow-x-auto whitespace-pre-wrap break-all">
              {JSON.stringify(entry.args, null, 2)}
            </pre>
          </div>
          <div>
            <span className="font-semibold text-slate-500">result: </span>
            <pre className="mt-0.5 max-h-48 overflow-auto whitespace-pre-wrap break-all">
              {JSON.stringify(entry.result, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}

function getIstMealSlotPrompts(): { label: string; prompts: string[] } {
  const hourStr = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "numeric",
    hour12: false,
  }).format(new Date());
  const hour = Number(hourStr) % 24;
  if (hour >= 5 && hour < 11) {
    return {
      label: "Morning • IST",
      prompts: [
        "Light veg breakfast under 200",
        "Masala dosa nearby",
        "Order from Spice House 7",
      ],
    };
  }
  if (hour >= 11 && hour < 16) {
    return {
      label: "Lunch • IST",
      prompts: [
        "Spicy veg under 300 in 30 min",
        "Light jain lunch",
        "Order from Spice House 7",
      ],
    };
  }
  if (hour >= 16 && hour < 20) {
    return {
      label: "Evening Snacks • IST",
      prompts: [
        "Quick snack under 200",
        "Spicy veg under 300 in 30 min",
        "Order from Spice House 7",
      ],
    };
  }
  return {
    label: "Dinner & Late Night • IST",
    prompts: [
      "Veg dinner without dairy under 350",
      "Spicy veg under 300 in 30 min",
      "Order from Spice House 7",
    ],
  };
}

export function ChatPanel({
  isAuthenticated,
  sessionId,
  usualOrder,
  onSessionUpdate,
  onTurnComplete,
  onOrderUsual,
  onSwitchToManual,
}: ChatPanelProps) {
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [liveTools, setLiveTools] = useState<ToolTraceEntry[]>([]);
  const [fallbackBanner, setFallbackBanner] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mealSlot, setMealSlot] = useState<{ label: string; prompts: string[] }>({
    label: "Popular now",
    prompts: [
      "Spicy veg under 300 in 30 min",
      "Show me top rated dishes nearby",
      "Order from Spice House 7",
    ],
  });
  const bottomRef = useRef<HTMLDivElement | null>(null);

  React.useEffect(() => {
    setMealSlot(getIstMealSlotPrompts());
  }, []);

  const scrollToBottom = () => {
    setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 40);
  };

  const sendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || sending || !isAuthenticated) return;
    setError(null);
    setSending(true);
    setLiveTools([]);
    const userMsg: ChatMessageItem = {
      id: `u-${Date.now()}`,
      role: "user",
      content: trimmed,
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    scrollToBottom();

    const streamedTools: ToolTraceEntry[] = [];
    try {
      const resp = await streamChatTurn({
        message: trimmed,
        session_id: sessionId,
        onTool: (tool) => {
          streamedTools.push(tool);
          setLiveTools([...streamedTools]);
          scrollToBottom();
        },
      });
      onSessionUpdate(
        resp.session_id,
        resp.pending_confirmation_id,
        resp.high_value_stage
      );
      if (resp.fallback_mode) {
        setFallbackBanner(true);
      }
      const assistantMsg: ChatMessageItem = {
        id: `a-${Date.now()}`,
        role: "assistant",
        content: resp.reply,
        tool_trace: resp.tool_trace.length > 0 ? resp.tool_trace : streamedTools,
        provider_used: resp.provider_used,
        model_used: resp.model_used,
        failover_used: resp.failover_used,
        fallback_mode: resp.fallback_mode,
        trace_id: resp.trace_id ?? null,
        trace_url: resp.trace_url ?? null,
        recommended_dishes: extractRecommendedDishes(
          resp.tool_trace.length > 0 ? resp.tool_trace : streamedTools
        ),
      };
      setMessages((prev) => [...prev, assistantMsg]);
      onTurnComplete(resp.order);
      scrollToBottom();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach Genie.");
    } finally {
      setLiveTools([]);
      setSending(false);
    }
  };

  return (
    <div className="flex h-[640px] flex-col overflow-hidden rounded-2xl border border-stone-200 bg-white shadow-sm">
      {/* Banner if both LLMs failed */}
      {fallbackBanner && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-900">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
            AI chat assistants are temporarily unavailable. Direct ordering is fully online.
          </div>
          <button
            type="button"
            onClick={onSwitchToManual}
            className="rounded-md bg-amber-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-amber-700"
          >
            Open Manual Browse
          </button>
        </div>
      )}

      {/* Messages area */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-twiggy-100 text-twiggy-600">
              <Sparkles className="h-6 w-6" />
            </div>
            <h2 className="text-base font-semibold text-slate-900">
              Ask Twiggy Genie
            </h2>
            <p className="mt-1 max-w-sm text-xs text-slate-500">
              Genie searches safe local dishes in your city and prepares a preview — it never places an order without your explicit confirmation.
            </p>
            {isAuthenticated && (
              <div className="mt-4 space-y-2">
                <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
                  Suggested for {mealSlot.label}
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  {mealSlot.prompts.map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => sendMessage(p)}
                      className="rounded-full border border-stone-200 bg-stone-50 px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:border-twiggy-500 hover:bg-twiggy-50"
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`flex flex-col ${
              msg.role === "user" ? "items-end" : "items-start"
            }`}
          >
            <div
              className={`max-w-[90%] rounded-2xl px-4 py-2.5 ${
                msg.role === "user"
                  ? "bg-twiggy-500 text-sm text-white shadow-sm"
                  : "border border-stone-200 bg-stone-50 text-slate-800"
              }`}
            >
              {msg.role === "user" ? (
                <p className="whitespace-pre-wrap">{msg.content}</p>
              ) : (
                <SafeMessage text={msg.content} />
              )}
            </div>

            {msg.role === "assistant" && msg.recommended_dishes && msg.recommended_dishes.length > 0 && (
              <div className="mt-2 grid w-full max-w-[92%] gap-2 sm:grid-cols-2">
                {msg.recommended_dishes.map((d) => (
                  <div
                    key={d.dish_id}
                    className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-2.5 text-xs"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-semibold text-slate-900">{d.name}</span>
                      <span className="font-semibold text-slate-900">₹{d.price}</span>
                    </div>
                    {d.restaurant_name && (
                      <p className="text-[11px] text-slate-500">{d.restaurant_name}</p>
                    )}
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-white px-1.5 py-0.5 font-medium text-slate-700 ring-1 ring-stone-200">
                        <Clock className="h-2.5 w-2.5" /> {d.eta_minutes}m
                      </span>
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-white px-1.5 py-0.5 font-medium text-slate-700 ring-1 ring-stone-200">
                        <Flame className="h-2.5 w-2.5 text-orange-500" /> spice {d.spice_level}/5
                      </span>
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
                        <ShieldCheck className="h-2.5 w-2.5" /> Why: {d.safety_note}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {msg.role === "assistant" &&
              ((msg.tool_trace && msg.tool_trace.length > 0) ||
                msg.trace_url ||
                msg.trace_id) && (
                <div className="mt-1.5 w-full max-w-[90%] space-y-1">
                  {msg.tool_trace?.map((entry, i) => (
                    <ToolTracePill key={`${msg.id}-t-${i}`} entry={entry} />
                  ))}
                  {(msg.trace_url || msg.trace_id) && (
                    <div className="flex items-center gap-2 px-1 pt-0.5 text-[10px] text-slate-500">
                      {msg.trace_url ? (
                        <a
                          href={msg.trace_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 rounded-full border border-stone-200 bg-stone-50 px-2 py-0.5 font-medium text-slate-600 transition hover:border-twiggy-300 hover:text-twiggy-700"
                        >
                          View Trace
                          {msg.trace_id && (
                            <span className="font-mono text-[9px] text-slate-400">
                              {msg.trace_id.slice(0, 8)}
                            </span>
                          )}
                        </a>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full border border-stone-200 bg-stone-50 px-2 py-0.5 font-mono text-[9px] text-slate-500">
                          Trace {msg.trace_id?.slice(0, 8)}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              )}

            {msg.role === "assistant" && msg.provider_used && (
              <span className="mt-1 text-[10px] text-slate-400">
                {msg.provider_used} • {msg.model_used}
                {msg.failover_used ? " (failover)" : ""}
              </span>
            )}
          </div>
        ))}

        {sending && (
          <div className="space-y-1.5">
            {liveTools.map((entry, i) => (
              <div key={`live-${i}`} className="max-w-[90%]">
                <ToolTracePill entry={entry} />
              </div>
            ))}
            <div className="inline-flex items-center gap-2 rounded-2xl border border-stone-200 bg-stone-50 px-4 py-2 text-xs text-slate-500">
              <span className="h-2 w-2 animate-pulse rounded-full bg-twiggy-500" />
              Genie is checking live menus & safety gates...
            </div>
          </div>
        )}

        {error && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* G2 "Order your usual" chip */}
      {isAuthenticated && usualOrder && (
        <div className="border-t border-stone-100 bg-twiggy-50/70 px-4 py-2">
          <button
            type="button"
            onClick={() => onOrderUsual(usualOrder)}
            disabled={sending}
            className="inline-flex items-center gap-1.5 rounded-full border border-twiggy-200 bg-white px-3 py-1 text-xs font-medium text-twiggy-700 shadow-xs transition hover:bg-twiggy-50"
          >
            <History className="h-3.5 w-3.5" />
            Order your usual: {usualOrder.dish_name} ×{usualOrder.quantity} (₹
            {usualOrder.price * usualOrder.quantity}, {usualOrder.safety_note})
          </button>
        </div>
      )}

      {/* Composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          sendMessage(input);
        }}
        className="flex items-center gap-2 border-t border-stone-200 bg-white p-3"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={!isAuthenticated || sending}
          placeholder={
            isAuthenticated
              ? 'Try "spicy veg under 300 in 30 min" or "moongfali mat dalna"'
              : "Start a Quick Demo Profile or Log in to chat..."
          }
          className="flex-1 rounded-xl border border-stone-300 bg-stone-50 px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-twiggy-500 focus:bg-white focus:outline-none disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={!isAuthenticated || sending || !input.trim()}
          className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-twiggy-500 text-white shadow-sm transition hover:bg-twiggy-600 disabled:opacity-50"
          aria-label="Send message"
        >
          <Send className="h-4 w-4" />
        </button>
      </form>
    </div>
  );
}
