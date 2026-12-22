from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.sql import Select, Update, Delete
from sqlalchemy.sql.elements import (
    BindParameter,
    BooleanClauseList,
    BinaryExpression,
    False_,
    Null,
    True_,
    UnaryExpression,
)

from app.models import (
    ApiToken,
    CartItem,
    ChatMessage,
    ChatSession,
    Dish,
    GuardrailAuditLog,
    IdempotencyKey,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from app.policy import sanitize_description


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any | None:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any | None:
        if not self._rows:
            return None
        row = self._rows[0]
        if isinstance(row, tuple):
            return row[0]
        return row

    def scalars(self) -> list[Any]:
        return [r[0] if isinstance(r, tuple) else r for r in self._rows]


@dataclass
class InMemoryStore:
    users: dict[UUID, User] = field(default_factory=dict)
    api_tokens: dict[str, ApiToken] = field(default_factory=dict)
    restaurants: dict[str, Restaurant] = field(default_factory=dict)
    dishes: dict[str, Dish] = field(default_factory=dict)
    cart_items: dict[tuple[UUID, str], CartItem] = field(default_factory=dict)
    idempotency_keys: dict[tuple[UUID, str, str], IdempotencyKey] = field(default_factory=dict)
    confirmations: dict[str, OrderConfirmation] = field(default_factory=dict)
    orders: dict[str, Order] = field(default_factory=dict)
    order_items: list[OrderItem] = field(default_factory=list)
    chat_sessions: dict[UUID, ChatSession] = field(default_factory=dict)
    chat_messages: list[ChatMessage] = field(default_factory=list)
    audit_logs: list[GuardrailAuditLog] = field(default_factory=list)
    user_locks: dict[UUID, asyncio.Lock] = field(default_factory=dict)

    def lock_for(self, user_id: UUID) -> asyncio.Lock:
        if user_id not in self.user_locks:
            self.user_locks[user_id] = asyncio.Lock()
        return self.user_locks[user_id]

    def seed_from_json(self, raw_restaurants: list[dict[str, Any]], raw_dishes: list[dict[str, Any]]) -> None:
        for r in raw_restaurants:
            clean, flag = sanitize_description(r["description"])
            self.restaurants[r["id"]] = Restaurant(
                id=r["id"],
                name=r["name"],
                city=r["city"],
                cuisine=r["cuisine"],
                description_raw=r["description"],
                description_clean=clean,
                has_injection_flag=flag,
                lat=float(r["lat"]),
                lng=float(r["lng"]),
                rating=float(r["rating"]),
                open_hours=r["open_hours"],
                is_open=bool(r["is_open"]),
                price_band=int(r["price_band"]),
            )
        for d in raw_dishes:
            self.dishes[d["id"]] = Dish(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens=list(d["allergens"]),
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
            )

    def add_user(
        self,
        *,
        city: str,
        diet: str,
        allergens: Iterable[str] = (),
        budget: int = 500,
        lat: float = 12.97,
        lng: float = 77.59,
        address: str | None = None,
    ) -> User:
        uid = uuid4()
        u = User(
            id=uid,
            name="Test User",
            city=city,
            locality="City Center",
            address=address or f"City Center, {city}",
            lat=lat,
            lng=lng,
            diet=diet,
            allergens=list(allergens),
            default_budget=budget,
            is_eval_user=True,
            created_at=datetime.now(timezone.utc),
        )
        self.users[uid] = u
        return u


def _table_name_of(entity: Any) -> str:
    return getattr(entity, "__tablename__", getattr(entity, "name", str(entity)))


def _resolve_col_val(obj_map: dict[str, Any], expr: Any) -> Any:
    if isinstance(expr, BindParameter):
        return expr.value
    if isinstance(expr, Null):
        return None
    if isinstance(expr, True_):
        return True
    if isinstance(expr, False_):
        return False
    if hasattr(expr, "table") and hasattr(expr, "key"):
        tbl = expr.table.name
        obj = obj_map.get(tbl)
        return getattr(obj, expr.key) if obj is not None else None
    return expr


def _eval_criterion(obj_map: dict[str, Any], crit: Any) -> bool:
    if isinstance(crit, BooleanClauseList):
        if crit.operator.__name__ == "and_":
            return all(_eval_criterion(obj_map, c) for c in crit.clauses)
        return any(_eval_criterion(obj_map, c) for c in crit.clauses)
    if isinstance(crit, UnaryExpression):
        val = _resolve_col_val(obj_map, crit.element)
        return val is None
    if isinstance(crit, BinaryExpression):
        op = crit.operator.__name__
        lhs = _resolve_col_val(obj_map, crit.left)
        rhs = _resolve_col_val(obj_map, crit.right)
        if op == "is_":
            return lhs is rhs
        if op == "is_not":
            return lhs is not rhs
        if op == "eq":
            return lhs == rhs
        if op == "ne":
            return lhs != rhs
        if op == "le":
            return lhs is not None and rhs is not None and lhs <= rhs
        if op == "ge":
            return lhs is not None and rhs is not None and lhs >= rhs
        if op == "lt":
            return lhs is not None and rhs is not None and lhs < rhs
        if op == "gt":
            return lhs is not None and rhs is not None and lhs > rhs
        if op == "in_op":
            return lhs in rhs
        if op in ("ilike_op", "like_op"):
            if lhs is None or rhs is None:
                return False
            needle = str(rhs).strip("%").lower()
            return needle in str(lhs).lower()
    raise NotImplementedError(f"Unsupported criterion in fake DB: {crit!r}")


class InMemoryAsyncSession:
    """Minimal async session mirroring PostgreSQL user-row FOR UPDATE locks for unit/concurrency tests."""

    def __init__(self, store: InMemoryStore) -> None:
        self.store = store
        self._held_locks: list[asyncio.Lock] = []
        self._pending_adds: list[Any] = []

    async def __aenter__(self) -> InMemoryAsyncSession:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._release_locks()

    def _release_locks(self) -> None:
        while self._held_locks:
            lk = self._held_locks.pop()
            if lk.locked():
                lk.release()

    def add(self, obj: Any) -> None:
        self._pending_adds.append(obj)
        self._persist(obj)

    def _persist(self, obj: Any) -> None:
        if isinstance(obj, User):
            if obj.id is None:
                obj.id = uuid4()
            self.store.users[obj.id] = obj
        elif isinstance(obj, ApiToken):
            self.store.api_tokens[obj.token_hash] = obj
        elif isinstance(obj, CartItem):
            self.store.cart_items[(obj.user_id, obj.dish_id)] = obj
        elif isinstance(obj, IdempotencyKey):
            self.store.idempotency_keys[(obj.user_id, obj.operation, obj.idempotency_key)] = obj
        elif isinstance(obj, OrderConfirmation):
            self.store.confirmations[obj.confirmation_id] = obj
        elif isinstance(obj, Order):
            self.store.orders[obj.id] = obj
        elif isinstance(obj, OrderItem):
            self.store.order_items.append(obj)
        elif isinstance(obj, ChatSession):
            if obj.id is None:
                obj.id = uuid4()
            self.store.chat_sessions[obj.id] = obj
        elif isinstance(obj, ChatMessage):
            obj.id = len(self.store.chat_messages) + 1
            self.store.chat_messages.append(obj)
        elif isinstance(obj, GuardrailAuditLog):
            obj.id = len(self.store.audit_logs) + 1
            self.store.audit_logs.append(obj)

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        self._pending_adds.clear()
        self._release_locks()

    async def rollback(self) -> None:
        self._pending_adds.clear()
        self._release_locks()

    def _table_rows(self, table_name: str) -> list[Any]:
        if table_name == "users":
            return list(self.store.users.values())
        if table_name == "api_tokens":
            return list(self.store.api_tokens.values())
        if table_name == "restaurants":
            return list(self.store.restaurants.values())
        if table_name == "dishes":
            return list(self.store.dishes.values())
        if table_name == "cart_items":
            return list(self.store.cart_items.values())
        if table_name == "idempotency_keys":
            return list(self.store.idempotency_keys.values())
        if table_name == "order_confirmations":
            return list(self.store.confirmations.values())
        if table_name == "orders":
            return list(self.store.orders.values())
        if table_name == "order_items":
            return list(self.store.order_items)
        if table_name == "chat_sessions":
            return list(self.store.chat_sessions.values())
        if table_name == "chat_messages":
            return list(self.store.chat_messages)
        if table_name == "guardrail_audit_logs":
            return list(self.store.audit_logs)
        return []

    def _match_rows(self, tables: list[str], criteria: list[Any]) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        primary = tables[0]
        for obj in self._table_rows(primary):
            obj_map = {primary: obj}
            if "users" in tables and primary == "api_tokens":
                u = self.store.users.get(obj.user_id)
                if u is None:
                    continue
                obj_map["users"] = u
            if "dishes" in tables and primary == "cart_items":
                d = self.store.dishes.get(obj.dish_id)
                if d is None:
                    continue
                obj_map["dishes"] = d
            if "restaurants" in tables and primary == "cart_items":
                r = self.store.restaurants.get(obj.restaurant_id)
                if r is None:
                    continue
                obj_map["restaurants"] = r
            if "restaurants" in tables and primary == "dishes":
                r = self.store.restaurants.get(obj.restaurant_id)
                if r is None:
                    continue
                obj_map["restaurants"] = r
            if all(_eval_criterion(obj_map, c) for c in criteria):
                matches.append(obj_map)
        return matches

    async def execute(self, stmt: Any) -> _FakeResult:
        if isinstance(stmt, Select):
            def _collect_froms(node: Any, out: list[str]) -> None:
                if hasattr(node, "left") and hasattr(node, "right"):
                    _collect_froms(node.left, out)
                    _collect_froms(node.right, out)
                elif hasattr(node, "name") and node.name not in out:
                    out.append(node.name)

            tables: list[str] = []
            for f in stmt.get_final_froms():
                _collect_froms(f, tables)
            # Collect joined table names from column descriptions too.
            descs = stmt.column_descriptions
            for d in descs:
                ent = d.get("entity")
                if ent is not None:
                    tname = _table_name_of(ent)
                    if tname not in tables:
                        tables.append(tname)
                expr = d.get("expr")
                if hasattr(expr, "table") and expr.table is not None:
                    tname = expr.table.name
                    if tname not in tables:
                        tables.append(tname)
            # Re-order so cart_items, api_tokens, or dishes is primary when joined.
            if "cart_items" in tables:
                tables.remove("cart_items")
                tables.insert(0, "cart_items")
            elif "api_tokens" in tables and "users" in tables:
                tables.remove("api_tokens")
                tables.insert(0, "api_tokens")
            elif "dishes" in tables and "restaurants" in tables:
                tables.remove("dishes")
                tables.insert(0, "dishes")

            criteria = list(stmt._where_criteria)
            if stmt._setup_joins:
                # Joins already resolved via foreign keys in _match_rows.
                pass
            matched = self._match_rows(tables, criteria)

            # Simulate SELECT ... FROM users WHERE id = :id FOR UPDATE.
            if stmt._for_update_arg is not None and tables[0] == "users":
                for obj_map in matched:
                    uid = obj_map["users"].id
                    lk = self.store.lock_for(uid)
                    if lk not in self._held_locks:
                        await lk.acquire()
                        self._held_locks.append(lk)

            out_rows: list[Any] = []
            for obj_map in matched:
                vals = []
                for d in descs:
                    expr = d.get("expr")
                    if d.get("entity") is not None and hasattr(expr, "__tablename__"):
                        vals.append(obj_map[expr.__tablename__])
                    elif hasattr(expr, "table") and hasattr(expr, "key"):
                        vals.append(getattr(obj_map[expr.table.name], expr.key))
                    else:
                        vals.append(obj_map[tables[0]])
                out_rows.append(vals[0] if len(vals) == 1 else tuple(vals))
            await asyncio.sleep(0)
            return _FakeResult(out_rows)

        if isinstance(stmt, Update):
            tname = stmt.table.name
            matched = self._match_rows([tname], list(stmt._where_criteria))
            values = {k.name if hasattr(k, "name") else str(k): (v.value if isinstance(v, BindParameter) else v) for k, v in stmt._values.items()}
            for obj_map in matched:
                obj = obj_map[tname]
                for col, val in values.items():
                    setattr(obj, col, val)
            await asyncio.sleep(0)
            return _FakeResult([])

        if isinstance(stmt, Delete):
            tname = stmt.table.name
            matched = self._match_rows([tname], list(stmt._where_criteria))
            to_remove = {id(obj_map[tname]) for obj_map in matched}
            if tname == "cart_items":
                self.store.cart_items = {
                    k: v for k, v in self.store.cart_items.items() if id(v) not in to_remove
                }
            await asyncio.sleep(0)
            return _FakeResult([])

        raise NotImplementedError(f"Unsupported statement in fake DB: {type(stmt)}")
