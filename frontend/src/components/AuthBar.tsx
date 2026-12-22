"use client";

import React, { useState } from "react";
import { LogOut, ShieldCheck, SlidersHorizontal, Sparkles, UserCheck, X } from "lucide-react";
import {
  ALLERGENS,
  CITIES,
  type Diet,
  type LocalityOption,
  type UserProfile,
} from "@/lib/types";
import { issueEvalToken, login, logout, signup, updateProfile } from "@/lib/api";

interface AuthBarProps {
  profile: UserProfile | null;
  localitiesMap: Record<string, LocalityOption[]>;
  cartWarning: string | null;
  onAuthChange: (token: string | null, profile: UserProfile | null) => void;
  onProfileUpdated: (profile: UserProfile, warning: string | null) => void;
}

export function AuthBar({
  profile,
  localitiesMap,
  cartWarning,
  onAuthChange,
  onProfileUpdated,
}: AuthBarProps) {
  const [authModal, setAuthModal] = useState<"login" | "signup" | "demo" | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Auth form state
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState<string>(profile?.city || "Bengaluru");
  const [locality, setLocality] = useState<string>(profile?.locality || "City Center");
  const [diet, setDiet] = useState<Diet>(profile?.diet || "veg");
  const [allergens, setAllergens] = useState<string[]>(profile?.allergens || []);
  const [budget, setBudget] = useState<number>(profile?.budget || 500);

  const openProfileDrawer = () => {
    if (!profile) return;
    setName(profile.name || "");
    setCity(profile.city);
    setLocality(profile.locality || "City Center");
    setDiet(profile.diet);
    setAllergens([...(profile.allergens || [])]);
    setBudget(profile.budget);
    setError(null);
    setProfileOpen(true);
  };

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((item) => item !== a) : [...prev, a]
    );
  };

  const localityOptions = (localitiesMap[city] || [{ name: "City Center", lat: 0, lng: 0 }]).map(
    (l) => l.name
  );

  const handleCitySelect = (nextCity: string) => {
    setCity(nextCity);
    const nextLocs = localitiesMap[nextCity] || [];
    setLocality(nextLocs[0]?.name || "City Center");
  };

  const handleDemoSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await issueEvalToken({ diet, allergens, city, budget });
      onAuthChange(res.token, res.profile);
      setAuthModal(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start demo session.");
    } finally {
      setBusy(false);
    }
  };

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await login(email, password);
      onAuthChange(res.token, res.profile);
      setAuthModal(null);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleSignupSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await signup({
        email,
        password,
        name: name || "Twiggy User",
        city,
        locality,
        diet,
        allergens,
        budget,
      });
      onAuthChange(res.token, res.profile);
      setAuthModal(null);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign up failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleProfileSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await updateProfile({
        name: name || undefined,
        city,
        locality,
        diet,
        allergens,
        budget,
      });
      onProfileUpdated(res.profile, res.cart_warning || null);
      setProfileOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update profile.");
    } finally {
      setBusy(false);
    }
  };

  const handleLogout = async () => {
    setBusy(true);
    try {
      await logout();
    } finally {
      onAuthChange(null, null);
      setBusy(false);
    }
  };

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-stone-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-twiggy-500 text-white shadow-sm">
              <Sparkles className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-slate-900">
                Twiggy Genie
              </h1>
              <p className="flex items-center gap-1 text-xs text-slate-500">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                Deterministic safety gates • Remote MCP
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {profile ? (
              <>
                <div className="hidden items-center gap-1.5 rounded-full border border-stone-200 bg-stone-50 px-3 py-1 text-xs text-slate-700 md:flex">
                  <UserCheck className="h-3.5 w-3.5 text-emerald-600" />
                  <span className="font-medium">{profile.city}</span>
                  <span className="text-stone-400">•</span>
                  <span>{profile.locality}</span>
                  <span className="text-stone-400">•</span>
                  <span className="uppercase">{profile.diet}</span>
                  {profile.allergens.length > 0 && (
                    <>
                      <span className="text-stone-400">•</span>
                      <span className="text-rose-700">
                        no listed {profile.allergens.join(", ")}
                      </span>
                    </>
                  )}
                  <span className="text-stone-400">•</span>
                  <span>₹{profile.budget}</span>
                </div>
                <button
                  type="button"
                  onClick={openProfileDrawer}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-stone-100"
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" />
                  Profile
                </button>
                <button
                  type="button"
                  onClick={handleLogout}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-rose-50 hover:text-rose-700"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Log out
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setError(null);
                    setAuthModal("demo");
                  }}
                  className="rounded-lg bg-twiggy-500 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-twiggy-600"
                >
                  Quick Demo Profile
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setError(null);
                    setAuthModal("login");
                  }}
                  className="rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-stone-100"
                >
                  Log in
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setError(null);
                    setAuthModal("signup");
                  }}
                  className="rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-stone-100"
                >
                  Sign up
                </button>
              </>
            )}
          </div>
        </div>

        {cartWarning && (
          <div className="border-t border-amber-200 bg-amber-50 px-4 py-2 text-center text-xs font-medium text-amber-900">
            {cartWarning}
          </div>
        )}
      </header>

      {/* Auth Modal (Quick Demo / Login / Sign Up) */}
      {authModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-xs">
          <div className="w-full max-w-md rounded-2xl border border-stone-200 bg-white p-5 shadow-xl">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-base font-semibold text-slate-900">
                {authModal === "demo"
                  ? "Quick Demo Profile"
                  : authModal === "login"
                  ? "Log in to Twiggy Genie"
                  : "Create Account"}
              </h2>
              <button
                type="button"
                onClick={() => setAuthModal(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-stone-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {error && (
              <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </div>
            )}

            {authModal === "login" ? (
              <form onSubmit={handleLoginSubmit} className="space-y-3">
                <input
                  type="email"
                  required
                  placeholder="Email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-twiggy-500 focus:outline-none"
                />
                <input
                  type="password"
                  required
                  placeholder="Password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-twiggy-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={busy}
                  className="w-full rounded-lg bg-twiggy-500 py-2 text-sm font-semibold text-white hover:bg-twiggy-600 disabled:opacity-60"
                >
                  {busy ? "Signing in..." : "Log in"}
                </button>
              </form>
            ) : (
              <form
                onSubmit={authModal === "demo" ? handleDemoSubmit : handleSignupSubmit}
                className="space-y-3"
              >
                {authModal === "signup" && (
                  <>
                    <input
                      type="text"
                      required
                      placeholder="Full name"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-twiggy-500 focus:outline-none"
                    />
                    <input
                      type="email"
                      required
                      placeholder="Email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-twiggy-500 focus:outline-none"
                    />
                    <input
                      type="password"
                      required
                      minLength={6}
                      placeholder="Password (min 6 chars)"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm focus:border-twiggy-500 focus:outline-none"
                    />
                  </>
                )}

                <div className="grid grid-cols-2 gap-2">
                  <label className="text-xs font-medium text-slate-600">
                    City
                    <select
                      value={city}
                      onChange={(e) => handleCitySelect(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                    >
                      {CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="text-xs font-medium text-slate-600">
                    Diet
                    <select
                      value={diet}
                      onChange={(e) => setDiet(e.target.value as Diet)}
                      className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                    >
                      <option value="veg">Veg</option>
                      <option value="jain">Jain</option>
                      <option value="eggetarian">Eggetarian</option>
                      <option value="nonveg">Non-Veg</option>
                    </select>
                  </label>
                </div>

                {authModal === "signup" && (
                  <label className="block text-xs font-medium text-slate-600">
                    Locality
                    <select
                      value={locality}
                      onChange={(e) => setLocality(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                    >
                      {localityOptions.map((loc) => (
                        <option key={loc} value={loc}>
                          {loc}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                <label className="block text-xs font-medium text-slate-600">
                  Default Budget (₹)
                  <input
                    type="number"
                    min={50}
                    step={50}
                    value={budget}
                    onChange={(e) => setBudget(Number(e.target.value) || 500)}
                    className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </label>

                <div>
                  <span className="text-xs font-medium text-slate-600">
                    Allergens to exclude
                  </span>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {ALLERGENS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className={`rounded-full border px-2.5 py-1 text-xs font-medium transition ${
                            active
                              ? "border-rose-300 bg-rose-50 text-rose-700"
                              : "border-stone-200 bg-stone-50 text-slate-600 hover:bg-stone-100"
                          }`}
                        >
                          {a}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={busy}
                  className="w-full rounded-lg bg-twiggy-500 py-2 text-sm font-semibold text-white hover:bg-twiggy-600 disabled:opacity-60"
                >
                  {busy
                    ? "Starting..."
                    : authModal === "demo"
                    ? "Start Isolated Demo Session"
                    : "Create Account"}
                </button>
              </form>
            )}
          </div>
        </div>
      )}

      {/* Profile Editor Drawer */}
      {profileOpen && profile && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-xs">
          <div className="flex h-full w-full max-w-sm flex-col bg-white p-5 shadow-2xl">
            <div className="mb-4 flex items-center justify-between border-b border-stone-200 pb-3">
              <h2 className="text-base font-semibold text-slate-900">
                Edit Profile & Safety Rules
              </h2>
              <button
                type="button"
                onClick={() => setProfileOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-stone-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {error && (
              <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </div>
            )}

            <form onSubmit={handleProfileSave} className="flex flex-1 flex-col gap-3 overflow-y-auto">
              <label className="text-xs font-medium text-slate-600">
                Display Name
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-2 text-sm text-slate-900"
                />
              </label>

              <label className="text-xs font-medium text-slate-600">
                City (re-checks active cart)
                <select
                  value={city}
                  onChange={(e) => handleCitySelect(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                >
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>

              <label className="text-xs font-medium text-slate-600">
                Preset Locality (updates ETA coordinates)
                <select
                  value={locality}
                  onChange={(e) => setLocality(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                >
                  {localityOptions.map((loc) => (
                    <option key={loc} value={loc}>
                      {loc}
                    </option>
                  ))}
                </select>
              </label>

              <label className="text-xs font-medium text-slate-600">
                Diet
                <select
                  value={diet}
                  onChange={(e) => setDiet(e.target.value as Diet)}
                  className="mt-1 w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-sm text-slate-900"
                >
                  <option value="veg">Veg</option>
                  <option value="jain">Jain</option>
                  <option value="eggetarian">Eggetarian</option>
                  <option value="nonveg">Non-Veg</option>
                </select>
              </label>

              <label className="text-xs font-medium text-slate-600">
                Default Budget (₹)
                <input
                  type="number"
                  min={50}
                  step={50}
                  value={budget}
                  onChange={(e) => setBudget(Number(e.target.value) || 500)}
                  className="mt-1 w-full rounded-lg border border-stone-300 px-3 py-2 text-sm text-slate-900"
                />
              </label>

              <div>
                <span className="text-xs font-medium text-slate-600">
                  Allergens to exclude
                </span>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {ALLERGENS.map((a) => {
                    const active = allergens.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleAllergen(a)}
                        className={`rounded-full border px-2.5 py-1 text-xs font-medium transition ${
                          active
                            ? "border-rose-300 bg-rose-50 text-rose-700"
                            : "border-stone-200 bg-stone-50 text-slate-600 hover:bg-stone-100"
                        }`}
                      >
                        {a}
                      </button>
                    );
                  })}
                </div>
                <p className="mt-2 text-[11px] text-slate-500">
                  Safety notes always read &ldquo;no listed [allergen]&rdquo; because merchant labels may be incomplete.
                </p>
              </div>

              <div className="mt-auto pt-3">
                <button
                  type="submit"
                  disabled={busy}
                  className="w-full rounded-lg bg-twiggy-500 py-2 text-sm font-semibold text-white hover:bg-twiggy-600 disabled:opacity-60"
                >
                  {busy ? "Saving..." : "Save Profile"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
