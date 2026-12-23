export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export const CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export type City = (typeof CITIES)[number];

export const ALLERGENS = [
  "dairy",
  "egg",
  "gluten",
  "peanut",
  "shellfish",
  "soy",
  "tree_nut",
  "fish",
] as const;

export interface UserProfile {
  user_id?: string | null;
  name?: string | null;
  email?: string | null;
  city: string;
  locality: string;
  address: string;
  lat: number;
  lng: number;
  diet: Diet;
  allergens: string[];
  budget: number;
}

export interface AuthResponse {
  token: string;
  user_id: string;
  profile: UserProfile;
}

export interface LocalityOption {
  name: string;
  lat: number;
  lng: number;
}

export interface ProfileResponse {
  profile: UserProfile;
  available_localities: string[];
  cart_warning?: string | null;
  cart_issues: Array<{
    dish_id: string | null;
    dish_name?: string;
    violations: string[];
    allergen_hits: string[];
  }>;
}

export interface DishSummary {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  cuisine: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  eta_minutes: number;
  rating: number;
  open_hours: string;
  safety_note: string;
}

export interface CartItem {
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  prep_minutes: number;
}

export interface CartPayload {
  ok: boolean;
  items: CartItem[];
  restaurant: {
    restaurant_id: string;
    name: string;
    city: string;
    cuisine: string;
    is_open: boolean;
    open_hours: string;
  } | null;
  total_amount: number;
  eta_minutes: number | null;
  budget: number;
  budget_exceeded: boolean;
  requires_high_value_confirmation: boolean;
  safety_note: string;
  error_code?: string;
  message?: string;
  violations?: string[];
  existing_restaurant_id?: string;
}

export interface PreviewPayload extends CartPayload {
  confirmation_id?: string;
  delivery_address?: string;
  expires_at?: string;
}

export interface OrderItem {
  dish_id: string;
  dish_name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
}

export interface OrderPayload {
  order_id: string;
  confirmation_id: string;
  restaurant_id: string;
  restaurant_name: string | null;
  status: "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";
  status_mode: string;
  elapsed_seconds: number;
  can_cancel: boolean;
  total_amount: number;
  eta_minutes: number;
  delivery_address: string;
  placed_at: string;
  cancelled_at: string | null;
  items: OrderItem[];
}

export interface OrderStatusEvent {
  order_id: string;
  restaurant_name: string | null;
  status: OrderPayload["status"];
  status_mode: string;
  demo_note: string;
  elapsed_seconds: number;
  eta_minutes: number;
  total_amount: number;
  item_count: number;
}

export interface UsualOrderSuggestion {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  restaurant_name: string;
  price: number;
  spice_level: number;
  eta_minutes: number;
  quantity: number;
  times_ordered: number;
  safe_for_current_profile: boolean;
  safety_note: string;
}

export interface ToolTraceEntry {
  tool_name: string;
  args: Record<string, unknown>;
  ok: boolean;
  result: Record<string, unknown>;
}

export interface ChatResponse {
  session_id: string;
  reply: string;
  provider_used: string | null;
  model_used: string | null;
  failover_used: boolean;
  fallback_mode: boolean;
  tool_trace: ToolTraceEntry[];
  effective_constraints: {
    diet: string;
    allergens: string[];
    budget: number;
    safety_note: string;
  };
  pending_confirmation_id: string | null;
  high_value_stage: number;
  order: OrderPayload | null;
  trace_id?: string | null;
  trace_url?: string | null;
}

export interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  tool_trace?: ToolTraceEntry[];
  provider_used?: string | null;
  model_used?: string | null;
  failover_used?: boolean;
  fallback_mode?: boolean;
  trace_id?: string | null;
  trace_url?: string | null;
  recommended_dishes?: Array<{
    dish_id: string;
    name: string;
    restaurant_name?: string;
    price: number;
    eta_minutes: number;
    spice_level: number;
    safety_note: string;
  }>;
}
