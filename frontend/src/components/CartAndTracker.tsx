"use client";

import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Minus,
  Plus,
  ShoppingBag,
  Trash2,
  XCircle,
} from "lucide-react";
import type {
  CartPayload,
  OrderPayload,
  OrderStatusEvent,
  PreviewPayload,
} from "@/lib/types";
import {
  cancelOrder,
  confirmChatOrder,
  confirmOrder,
  previewOrder,
  streamOrderStatus,
  updateCartItem,
} from "@/lib/api";

const TRACKER_STEPS: Array<OrderPayload["status"]> = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

interface CartAndTrackerProps {
  isAuthenticated: boolean;
  cart: CartPayload | null;
  cartError: string | null;
  onCartError: (message: string | null) => void;
  activePreview: PreviewPayload | null;
  chatSessionId: string | null;
  activeOrder: OrderPayload | null;
  onCartUpdated: () => Promise<void>;
  onPreviewCreated: (preview: PreviewPayload | null) => void;
  onOrderPlaced: (order: OrderPayload) => void;
}

export function CartAndTracker({
  isAuthenticated,
  cart,
  cartError,
  onCartError,
  activePreview,
  chatSessionId,
  activeOrder,
  onCartUpdated,
  onPreviewCreated,
  onOrderPlaced,
}: CartAndTrackerProps) {
  const [busy, setBusy] = useState(false);
  const [highValueAckStep, setHighValueAckStep] = useState(false);
  const [liveStatus, setLiveStatus] = useState<OrderStatusEvent | null>(null);

  // Reset second-step ack whenever confirmation_id changes.
  useEffect(() => {
    setHighValueAckStep(false);
  }, [activePreview?.confirmation_id]);

  // Clear stale cart errors when cart is empty.
  useEffect(() => {
    if (!cart || cart.items.length === 0) {
      onCartError(null);
    }
  }, [cart, onCartError]);

  // Subscribe to GET /api/orders/{order_id}/stream via fetch ReadableStream.
  useEffect(() => {
    if (!isAuthenticated || !activeOrder) {
      setLiveStatus(null);
      return;
    }
    if (activeOrder.status === "CANCELLED" || activeOrder.status === "DELIVERED") {
      setLiveStatus((prev) =>
        prev && prev.order_id === activeOrder.order_id
          ? { ...prev, status: activeOrder.status }
          : null
      );
      return;
    }
    const controller = new AbortController();
    streamOrderStatus({
      order_id: activeOrder.order_id,
      signal: controller.signal,
      onStatus: (evt) =>
        setLiveStatus((prev) => {
          if (
            prev &&
            prev.order_id === evt.order_id &&
            prev.status === "CANCELLED" &&
            evt.status !== "CANCELLED"
          ) {
            return prev;
          }
          return evt;
        }),
    }).catch(() => {
      // Ignore abort/network errors during unmount.
    });
    return () => controller.abort();
  }, [isAuthenticated, activeOrder?.order_id, activeOrder?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleQty = async (dish_id: string, nextQty: number) => {
    setBusy(true);
    onCartError(null);
    try {
      const updated = await updateCartItem(dish_id, Math.max(0, nextQty));
      if (!updated.ok) {
        onCartError(updated.message || "Could not update cart item.");
        return;
      }
      onCartError(null);
      onPreviewCreated(null);
      await onCartUpdated();
    } catch (err) {
      onCartError(err instanceof Error ? err.message : "Could not update cart item.");
    } finally {
      setBusy(false);
    }
  };

  const handlePreview = async () => {
    setBusy(true);
    onCartError(null);
    try {
      const prev = await previewOrder();
      if (!prev.ok) {
        onCartError(prev.message || "Cart failed validation.");
        return;
      }
      onCartError(null);
      onPreviewCreated(prev);
    } catch (err) {
      onCartError(err instanceof Error ? err.message : "Failed to preview order.");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async (confirmHighValue: boolean) => {
    if (!activePreview?.confirmation_id) return;
    setBusy(true);
    onCartError(null);
    try {
      const res = chatSessionId
        ? await confirmChatOrder({
            session_id: chatSessionId,
            confirmation_id: activePreview.confirmation_id,
            confirm_high_value: confirmHighValue,
          })
        : await confirmOrder({
            confirmation_id: activePreview.confirmation_id,
            confirm_high_value: confirmHighValue,
          });
      if (!res.ok || !res.order) {
        onCartError(res.message || "Could not confirm order.");
        return;
      }
      onCartError(null);
      onPreviewCreated(null);
      await onCartUpdated();
      onOrderPlaced(res.order);
    } catch (err) {
      onCartError(err instanceof Error ? err.message : "Order confirmation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCancelOrder = async () => {
    if (!activeOrder) return;
    setBusy(true);
    onCartError(null);
    try {
      const res = await cancelOrder(activeOrder.order_id);
      if (res.ok && res.order) {
        onCartError(null);
        onOrderPlaced(res.order);
        setLiveStatus((prev) =>
          prev ? { ...prev, status: "CANCELLED" } : null
        );
      } else {
        onCartError(res.message || "Could not cancel order.");
      }
    } catch (err) {
      onCartError(err instanceof Error ? err.message : "Cancel failed.");
    } finally {
      setBusy(false);
    }
  };

  const currentStatus =
    activeOrder?.status === "CANCELLED"
      ? "CANCELLED"
      : liveStatus?.status || activeOrder?.status || null;
  const canCancel = currentStatus === "PLACED" || currentStatus === "ACCEPTED";
  const isHighValue = Boolean(activePreview?.requires_high_value_confirmation);

  return (
    <div className="space-y-4">
      {/* Live Cart & Confirmation Gate */}
      <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <ShoppingBag className="h-4 w-4 text-twiggy-500" />
            Live Cart
          </h2>
          {cart?.restaurant && (
            <span className="rounded-full bg-stone-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
              {cart.restaurant.name}
            </span>
          )}
        </div>

        {cartError && (
          <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {cartError}
          </div>
        )}

        {!isAuthenticated ? (
          <p className="text-xs text-slate-500">
            Sign in or start a Quick Demo Profile to manage your cart.
          </p>
        ) : !cart || cart.items.length === 0 ? (
          <p className="py-6 text-center text-xs text-slate-400">
            Your cart is empty.
          </p>
        ) : (
          <div className="space-y-3">
            <ul className="divide-y divide-stone-100">
              {cart.items.map((item) => (
                <li
                  key={item.dish_id}
                  className="flex items-center justify-between gap-2 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-semibold text-slate-900">
                      {item.name}
                    </p>
                    <p className="text-[11px] text-slate-500">
                      ₹{item.unit_price} each • spice {item.spice_level}/5
                    </p>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleQty(item.dish_id, item.quantity - 1)}
                      className="rounded-md border border-stone-200 p-1 text-slate-600 hover:bg-stone-100"
                      aria-label="Decrease quantity"
                    >
                      <Minus className="h-3 w-3" />
                    </button>
                    <span className="w-6 text-center text-xs font-semibold">
                      {item.quantity}
                    </span>
                    <button
                      type="button"
                      disabled={busy || item.quantity >= 50}
                      onClick={() => handleQty(item.dish_id, item.quantity + 1)}
                      className="rounded-md border border-stone-200 p-1 text-slate-600 hover:bg-stone-100"
                      aria-label="Increase quantity"
                    >
                      <Plus className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleQty(item.dish_id, 0)}
                      className="ml-1 rounded-md p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      aria-label="Remove item"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </li>
              ))}
            </ul>

            <div className="space-y-1 border-t border-stone-200 pt-2.5 text-xs">
              <div className="flex justify-between font-semibold text-slate-900">
                <span>Subtotal (no extra fees)</span>
                <span>₹{cart.total_amount}</span>
              </div>
              <div className="flex justify-between text-slate-500">
                <span>Estimated ETA</span>
                <span className="inline-flex items-center gap-1">
                  <Clock className="h-3 w-3" /> {cart.eta_minutes} min
                </span>
              </div>
              <p className="text-[11px] text-emerald-700">
                Safety check: {cart.safety_note}
              </p>
              {cart.budget_exceeded && (
                <p className="flex items-center gap-1 text-[11px] font-medium text-amber-700">
                  <AlertTriangle className="h-3 w-3" />
                  Exceeds your ₹{cart.budget} budget.
                </p>
              )}
            </div>

            {!activePreview?.confirmation_id ? (
              <button
                type="button"
                disabled={busy}
                onClick={handlePreview}
                className="w-full rounded-xl bg-slate-900 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-60"
              >
                Preview Order & Mint Confirmation
              </button>
            ) : (
              <div className="space-y-2 rounded-xl border border-emerald-200 bg-emerald-50/70 p-3">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-semibold text-emerald-900">
                    Preview Locked
                  </span>
                  <span className="font-mono text-emerald-700">
                    {activePreview.confirmation_id}
                  </span>
                </div>
                {activePreview.delivery_address && (
                  <p className="text-[11px] text-slate-600">
                    Deliver to: {activePreview.delivery_address}
                  </p>
                )}

                {isHighValue && !highValueAckStep ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setHighValueAckStep(true)}
                    className="w-full rounded-lg bg-amber-600 py-2 text-xs font-semibold text-white hover:bg-amber-700"
                  >
                    Step 1: Review High-Value Order (₹{activePreview.total_amount})
                  </button>
                ) : isHighValue ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleConfirm(true)}
                    className="w-full rounded-lg bg-rose-600 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
                  >
                    Confirm High-Value Order (&gt; ₹2,000) — ₹
                    {activePreview.total_amount}
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleConfirm(false)}
                    className="w-full rounded-lg bg-emerald-600 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
                  >
                    Confirm Order — ₹{activePreview.total_amount}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Live Demo-Speed (100s) Order Tracker */}
      {activeOrder && (
        <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Order {activeOrder.order_id}
              </h3>
              <p className="text-[11px] text-slate-500">
                {activeOrder.restaurant_name || activeOrder.restaurant_id} • ₹
                {activeOrder.total_amount}
              </p>
            </div>
            <span className="rounded-full bg-twiggy-100 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-twiggy-700">
              Demo Speed (100s)
            </span>
          </div>

          {currentStatus === "CANCELLED" ? (
            <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs font-medium text-rose-700">
              <XCircle className="h-4 w-4" />
              Order cancelled.
            </div>
          ) : (
            <ol className="space-y-2">
              {TRACKER_STEPS.map((step, idx) => {
                const curIdx = currentStatus
                  ? TRACKER_STEPS.indexOf(currentStatus)
                  : 0;
                const done = idx <= curIdx;
                return (
                  <li key={step} className="flex items-center gap-2.5 text-xs">
                    <CheckCircle2
                      className={`h-4 w-4 shrink-0 ${
                        done ? "text-emerald-600" : "text-stone-300"
                      }`}
                    />
                    <span
                      className={
                        done ? "font-semibold text-slate-900" : "text-slate-400"
                      }
                    >
                      {step.replaceAll("_", " ")}
                    </span>
                    {step === currentStatus && liveStatus && (
                      <span className="ml-auto font-mono text-[10px] text-slate-400">
                        {liveStatus.elapsed_seconds}s
                      </span>
                    )}
                  </li>
                );
              })}
            </ol>
          )}

          {canCancel && (
            <button
              type="button"
              disabled={busy}
              onClick={handleCancelOrder}
              className="mt-3 w-full rounded-lg border border-rose-200 bg-rose-50 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-100 disabled:opacity-60"
            >
              Cancel Order (allowed in PLACED / ACCEPTED)
            </button>
          )}
        </div>
      )}
    </div>
  );
}
