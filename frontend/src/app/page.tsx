"use client";

import React, { useCallback, useEffect, useState } from "react";
import { MessageSquare, UtensilsCrossed } from "lucide-react";
import type {
  CartPayload,
  LocalityOption,
  OrderPayload,
  PreviewPayload,
  UserProfile,
  UsualOrderSuggestion,
} from "@/lib/types";
import {
  addCartItem,
  fetchLocalities,
  getCart,
  getProfile,
  getStoredToken,
  listOrders,
  previewOrder,
  setStoredToken,
} from "@/lib/api";
import { AuthBar } from "@/components/AuthBar";
import { ChatPanel } from "@/components/ChatPanel";
import { CartAndTracker } from "@/components/CartAndTracker";
import { ManualBrowse } from "@/components/ManualBrowse";

export default function HomePage() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [localitiesMap, setLocalitiesMap] = useState<Record<string, LocalityOption[]>>({});
  const [cartWarning, setCartWarning] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"chat" | "manual">("chat");

  const [cart, setCart] = useState<CartPayload | null>(null);
  const [cartError, setCartError] = useState<string | null>(null);
  const [activePreview, setActivePreview] = useState<PreviewPayload | null>(null);
  const [chatSessionId, setChatSessionId] = useState<string | null>(null);
  const [activeOrder, setActiveOrder] = useState<OrderPayload | null>(null);
  const [usualOrder, setUsualOrder] = useState<UsualOrderSuggestion | null>(null);

  const switchTab = (next: "chat" | "manual") => {
    setCartError(null);
    setActiveTab(next);
  };

  const refreshCart = useCallback(async () => {
    try {
      const nextCart = await getCart();
      setCart(nextCart);
      if (!nextCart || nextCart.items.length === 0) {
        setCartError(null);
      }
    } catch {
      setCart(null);
      setCartError(null);
    }
  }, []);

  const refreshOrders = useCallback(async () => {
    try {
      const res = await listOrders();
      setUsualOrder(res.usual_order);
      if (res.orders.length > 0 && !activeOrder) {
        setActiveOrder(res.orders[0]);
      }
    } catch {
      setUsualOrder(null);
    }
  }, [activeOrder]);

  useEffect(() => {
    fetchLocalities().then(setLocalitiesMap).catch(() => {});
    const existing = getStoredToken();
    if (existing) {
      getProfile()
        .then((res) => {
          setProfile(res.profile);
          refreshCart();
          refreshOrders();
        })
        .catch(() => {
          setStoredToken(null);
          setProfile(null);
        });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const handleAuthChange = (token: string | null, nextProfile: UserProfile | null) => {
    setStoredToken(token);
    setProfile(nextProfile);
    setCartWarning(null);
    setCartError(null);
    setActivePreview(null);
    setChatSessionId(null);
    setActiveOrder(null);
    setUsualOrder(null);
    if (token && nextProfile) {
      refreshCart();
      refreshOrders();
    } else {
      setCart(null);
    }
  };

  const handleProfileUpdated = (nextProfile: UserProfile, warning: string | null) => {
    setProfile(nextProfile);
    setCartWarning(warning);
    setCartError(null);
    setActivePreview(null);
    refreshCart();
    refreshOrders();
  };

  const handleOrderUsual = async (usual: UsualOrderSuggestion) => {
    setCartError(null);
    const added = await addCartItem({
      dish_id: usual.dish_id,
      quantity: usual.quantity,
      replace_cart: true,
    });
    if (added.ok) {
      setCartError(null);
      await refreshCart();
      const prev = await previewOrder();
      if (prev.ok) {
        setActivePreview(prev);
      }
    } else {
      setCartError(added.message || "Could not add your usual order.");
    }
  };

  const handleSessionUpdate = (
    nextSessionId: string,
    pendingConfirmationId: string | null
  ) => {
    setChatSessionId(nextSessionId);
    if (!pendingConfirmationId) {
      setActivePreview(null);
    } else {
      // Refresh live cart + sync preview confirmation_id.
      getCart()
        .then((c) => {
          setCart(c);
          setActivePreview({
            ...c,
            confirmation_id: pendingConfirmationId,
          });
        })
        .catch(() => {});
    }
  };

  const handleTurnComplete = (order: OrderPayload | null) => {
    refreshCart();
    if (order) {
      setCartError(null);
      setActiveOrder(order);
      setActivePreview(null);
      refreshOrders();
    }
  };

  const handleOrderPlaced = (order: OrderPayload) => {
    setCartError(null);
    setActiveOrder(order);
    refreshOrders();
  };

  return (
    <div className="min-h-screen bg-stone-50">
      <AuthBar
        profile={profile}
        localitiesMap={localitiesMap}
        cartWarning={cartWarning}
        onAuthChange={handleAuthChange}
        onProfileUpdated={handleProfileUpdated}
      />

      <main className="mx-auto max-w-7xl px-4 py-5 sm:px-6">
        <div className="mb-3 flex items-center gap-2">
          <button
            type="button"
            onClick={() => switchTab("chat")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "chat"
                ? "bg-twiggy-500 text-white shadow-sm"
                : "border border-stone-200 bg-white text-slate-700 hover:bg-stone-100"
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5" />
            Genie Chat
          </button>
          <button
            type="button"
            onClick={() => switchTab("manual")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "manual"
                ? "bg-slate-900 text-white shadow-sm"
                : "border border-stone-200 bg-white text-slate-700 hover:bg-stone-100"
            }`}
          >
            <UtensilsCrossed className="h-3.5 w-3.5" />
            Manual Browse & Checkout
          </button>
        </div>

        <div className="grid gap-5 lg:grid-cols-12">
          <section className="lg:col-span-7">
            <div className={activeTab === "chat" ? "block" : "hidden"}>
              <ChatPanel
                key={profile?.user_id ?? "anon"}
                isAuthenticated={Boolean(profile)}
                sessionId={chatSessionId}
                usualOrder={usualOrder}
                onSessionUpdate={handleSessionUpdate}
                onTurnComplete={handleTurnComplete}
                onOrderUsual={handleOrderUsual}
                onSwitchToManual={() => switchTab("manual")}
              />
            </div>
            <div className={activeTab === "manual" ? "block" : "hidden"}>
              <ManualBrowse
                key={profile?.user_id ?? "anon"}
                isAuthenticated={Boolean(profile)}
                cartError={cartError}
                currentRestaurantName={cart?.restaurant?.name ?? null}
                onCartError={setCartError}
                onCartUpdated={refreshCart}
              />
            </div>
          </section>

          <aside className="lg:col-span-5">
            <CartAndTracker
              isAuthenticated={Boolean(profile)}
              cart={cart}
              cartError={cartError}
              onCartError={setCartError}
              activePreview={activePreview}
              chatSessionId={chatSessionId}
              activeOrder={activeOrder}
              onCartUpdated={refreshCart}
              onPreviewCreated={setActivePreview}
              onOrderPlaced={handleOrderPlaced}
            />
          </aside>
        </div>
      </main>
    </div>
  );
}
