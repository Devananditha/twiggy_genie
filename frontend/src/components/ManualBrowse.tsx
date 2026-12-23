"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, Clock, Flame, Plus, Search, ShieldCheck } from "lucide-react";
import type { DishSummary } from "@/lib/types";
import { addCartItem, searchDishes } from "@/lib/api";

interface ConflictPromptState {
  dish: DishSummary;
  existingRestaurantId: string;
  existingRestaurantLabel: string;
}

interface ConflictPayloadShape {
  error_code?: string;
  message?: string;
  existing_restaurant_id?: string;
  requested_restaurant_id?: string;
}

function extractConflict(
  errOrPayload: unknown,
  currentRestaurantName: string | null
): { existingRestaurantId: string; existingRestaurantLabel: string } | null {
  const payload: ConflictPayloadShape | undefined =
    errOrPayload && typeof errOrPayload === "object" && "payload" in errOrPayload
      ? ((errOrPayload as { payload?: ConflictPayloadShape }).payload ?? undefined)
      : (errOrPayload as ConflictPayloadShape | undefined);

  if (!payload || payload.error_code !== "CART_RESTAURANT_CONFLICT") {
    return null;
  }
  const existingId =
    payload.existing_restaurant_id ||
    payload.message?.match(/from\s+([A-Z]\d+)/i)?.[1] ||
    "another restaurant";
  const label =
    currentRestaurantName && existingId !== "another restaurant"
      ? `${currentRestaurantName} (${existingId})`
      : currentRestaurantName || existingId;
  return {
    existingRestaurantId: existingId,
    existingRestaurantLabel: label,
  };
}

interface ManualBrowseProps {
  isAuthenticated: boolean;
  cartError: string | null;
  currentRestaurantName?: string | null;
  onCartError: (message: string | null) => void;
  onCartUpdated: () => Promise<void>;
}

export function ManualBrowse({
  isAuthenticated,
  cartError,
  currentRestaurantName = null,
  onCartError,
  onCartUpdated,
}: ManualBrowseProps) {
  const [query, setQuery] = useState("");
  const [maxPrice, setMaxPrice] = useState<string>("");
  const [sortBy, setSortBy] = useState<"rating" | "price" | "eta">("rating");
  const [dishes, setDishes] = useState<DishSummary[]>([]);
  const [safetyNote, setSafetyNote] = useState("");
  const [loading, setLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [addingId, setAddingId] = useState<string | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [conflictPrompt, setConflictPrompt] = useState<ConflictPromptState | null>(null);
  const [addedMsg, setAddedMsg] = useState<string | null>(null);

  const runSearch = async () => {
    if (!isAuthenticated) return;
    setLoading(true);
    setSearchError(null);
    try {
      const res = await searchDishes({
        query: query.trim() || undefined,
        max_price: maxPrice ? Number(maxPrice) : undefined,
        sort_by: sortBy,
        limit: 20,
      });
      setDishes(res.dishes);
      setSafetyNote(res.safety_note);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Failed to load dishes.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isAuthenticated) {
      runSearch();
    } else {
      setDishes([]);
      setConflictPrompt(null);
      onCartError(null);
      setSearchError(null);
    }
  }, [isAuthenticated, sortBy]); // eslint-disable-line react-hooks/exhaustive-deps

  // Clear stale conflict prompt when the cart becomes empty.
  useEffect(() => {
    if (!currentRestaurantName) {
      setConflictPrompt(null);
    }
  }, [currentRestaurantName]);

  const handleAdd = async (dish: DishSummary) => {
    if (addingId || replacing) return;
    setAddingId(dish.dish_id);
    onCartError(null);
    setSearchError(null);
    setAddedMsg(null);
    try {
      const res = await addCartItem({ dish_id: dish.dish_id, quantity: 1 });
      if (!res.ok) {
        const conflict = extractConflict(res, currentRestaurantName);
        if (conflict) {
          setConflictPrompt({ dish, ...conflict });
          return;
        }
        onCartError(res.message || "Could not add dish.");
        return;
      }
      setConflictPrompt(null);
      onCartError(null);
      await onCartUpdated();
      setAddedMsg(`Added ${dish.name} to cart.`);
    } catch (err) {
      const conflict = extractConflict(err, currentRestaurantName);
      if (conflict) {
        setConflictPrompt({ dish, ...conflict });
        return;
      }
      onCartError(err instanceof Error ? err.message : "Add to cart failed.");
    } finally {
      setAddingId(null);
    }
  };

  const handleReplaceConfirm = async () => {
    if (!conflictPrompt || replacing) return;
    setReplacing(true);
    onCartError(null);
    setAddedMsg(null);
    const { dish } = conflictPrompt;
    try {
      const swapped = await addCartItem({
        dish_id: dish.dish_id,
        quantity: 1,
        replace_cart: true,
      });
      if (!swapped.ok) {
        onCartError(swapped.message || "Could not replace cart.");
        return;
      }
      setConflictPrompt(null);
      onCartError(null);
      await onCartUpdated();
      setAddedMsg(`Replaced cart with ${dish.name} from ${dish.restaurant_name}.`);
    } catch (err) {
      onCartError(err instanceof Error ? err.message : "Could not replace cart.");
    } finally {
      setReplacing(false);
    }
  };

  return (
    <div className="flex h-[640px] flex-col overflow-hidden rounded-2xl border border-stone-200 bg-white shadow-sm">
      <div className="border-b border-stone-200 bg-stone-50 p-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            runSearch();
          }}
          className="flex flex-wrap items-center gap-2"
        >
          <div className="relative flex-1 min-w-[160px]">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              disabled={!isAuthenticated}
              placeholder="Search dishes or restaurants..."
              className="w-full rounded-lg border border-stone-300 bg-white py-1.5 pl-8 pr-3 text-sm focus:border-twiggy-500 focus:outline-none"
            />
          </div>
          <input
            type="number"
            min={50}
            value={maxPrice}
            onChange={(e) => setMaxPrice(e.target.value)}
            disabled={!isAuthenticated}
            placeholder="Max ₹"
            className="w-24 rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-sm"
          />
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as "rating" | "price" | "eta")}
            disabled={!isAuthenticated}
            className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-sm"
          >
            <option value="rating">Sort: Rating</option>
            <option value="price">Sort: Price</option>
            <option value="eta">Sort: ETA</option>
          </select>
          <button
            type="submit"
            disabled={!isAuthenticated || loading}
            className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Filter
          </button>
        </form>
        {safetyNote && (
          <p className="mt-2 flex items-center gap-1 text-[11px] text-emerald-700">
            <ShieldCheck className="h-3.5 w-3.5" />
            Non-LLM direct catalog mode — filtered strictly for your profile ({safetyNote}).
          </p>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {conflictPrompt && (
          <div className="mb-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              <div className="flex-1 space-y-2">
                <p className="leading-relaxed">
                  Your cart currently has items from{" "}
                  <strong>{conflictPrompt.existingRestaurantLabel}</strong>. Replace your
                  cart with <strong>{conflictPrompt.dish.name}</strong> from{" "}
                  <strong>{conflictPrompt.dish.restaurant_name}</strong>?
                </p>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={replacing}
                    onClick={handleReplaceConfirm}
                    className="rounded-lg bg-twiggy-500 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-twiggy-600 disabled:opacity-60"
                  >
                    {replacing ? "Replacing cart..." : "Replace Cart & Add Item"}
                  </button>
                  <button
                    type="button"
                    disabled={replacing}
                    onClick={() => setConflictPrompt(null)}
                    className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-900 transition hover:bg-amber-100 disabled:opacity-60"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {(searchError || cartError) && (
          <div className="mb-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {searchError || cartError}
          </div>
        )}
        {addedMsg && (
          <div className="mb-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
            {addedMsg}
          </div>
        )}

        {!isAuthenticated ? (
          <p className="py-12 text-center text-xs text-slate-400">
            Start a Quick Demo Profile or Log in to browse safe dishes directly.
          </p>
        ) : loading ? (
          <p className="py-12 text-center text-xs text-slate-400">
            Loading safe dishes...
          </p>
        ) : dishes.length === 0 ? (
          <p className="py-12 text-center text-xs text-slate-400">
            No safe dishes matched your filters.
          </p>
        ) : (
          <div className="grid gap-2.5 sm:grid-cols-2">
            {dishes.map((dish) => (
              <div
                key={dish.dish_id}
                className="flex flex-col justify-between rounded-xl border border-stone-200 bg-white p-3 transition hover:border-twiggy-300"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold text-slate-900">
                      {dish.name}
                    </h3>
                    <span className="text-sm font-bold text-slate-900">
                      ₹{dish.price}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500">
                    {dish.restaurant_name} • {dish.cuisine}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-1.5 text-[10px]">
                    <span className="rounded-full bg-stone-100 px-2 py-0.5 font-medium text-slate-700">
                      {dish.veg_type}
                      {dish.jain_friendly ? " • jain" : ""}
                    </span>
                    <span className="inline-flex items-center gap-0.5 rounded-full bg-stone-100 px-2 py-0.5 font-medium text-slate-700">
                      <Clock className="h-2.5 w-2.5" /> {dish.eta_minutes}m
                    </span>
                    <span className="inline-flex items-center gap-0.5 rounded-full bg-stone-100 px-2 py-0.5 font-medium text-slate-700">
                      <Flame className="h-2.5 w-2.5 text-orange-500" /> {dish.spice_level}/5
                    </span>
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700">
                      ★ {dish.rating}
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={addingId === dish.dish_id || replacing}
                  onClick={() => handleAdd(dish)}
                  className="mt-3 inline-flex w-full items-center justify-center gap-1 rounded-lg bg-twiggy-500 py-1.5 text-xs font-semibold text-white transition hover:bg-twiggy-600 disabled:opacity-60"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {addingId === dish.dish_id ? "Adding..." : "Add to Cart"}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
