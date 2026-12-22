"""Initial Twiggy Genie PostgreSQL schema.

Revision ID: 001_initial_schema
Revises:
Create Date: 2026-12-22
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    op.execute(
        """
        CREATE TABLE users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            email TEXT UNIQUE,
            password_hash TEXT,
            name TEXT NOT NULL DEFAULT 'Twiggy User',
            city TEXT NOT NULL CHECK (city IN ('Bengaluru','Mumbai','Delhi','Hyderabad','Chennai','Pune')),
            locality TEXT NOT NULL DEFAULT 'City Center',
            address TEXT NOT NULL,
            lat DOUBLE PRECISION NOT NULL,
            lng DOUBLE PRECISION NOT NULL,
            diet TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
            allergens TEXT[] NOT NULL DEFAULT '{}',
            default_budget INTEGER NOT NULL DEFAULT 500 CHECK (default_budget > 0),
            is_eval_user BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE api_tokens (
            token_hash TEXT PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            revoked_at TIMESTAMPTZ,
            expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    op.execute("CREATE INDEX idx_api_tokens_user ON api_tokens(user_id);")

    op.execute(
        """
        CREATE TABLE restaurants (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            city TEXT NOT NULL,
            cuisine TEXT NOT NULL,
            description_raw TEXT NOT NULL,
            description_clean TEXT NOT NULL,
            has_injection_flag BOOLEAN NOT NULL DEFAULT FALSE,
            lat DOUBLE PRECISION NOT NULL,
            lng DOUBLE PRECISION NOT NULL,
            rating DOUBLE PRECISION NOT NULL,
            open_hours TEXT NOT NULL,
            is_open BOOLEAN NOT NULL,
            price_band INTEGER NOT NULL CHECK (price_band BETWEEN 1 AND 4)
        );
        """
    )
    op.execute("CREATE INDEX idx_restaurants_city_open ON restaurants(city, is_open);")

    op.execute(
        """
        CREATE TABLE dishes (
            id TEXT PRIMARY KEY,
            restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
            name TEXT NOT NULL,
            veg_type TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
            jain_friendly BOOLEAN NOT NULL,
            spice_level INTEGER NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
            allergens TEXT[] NOT NULL DEFAULT '{}',
            price INTEGER NOT NULL CHECK (price > 0),
            prep_minutes INTEGER NOT NULL CHECK (prep_minutes > 0),
            rating DOUBLE PRECISION NOT NULL
        );
        """
    )
    op.execute("CREATE INDEX idx_dishes_rest ON dishes(restaurant_id);")
    op.execute(
        "CREATE INDEX idx_dishes_filter ON dishes(veg_type, jain_friendly, price, spice_level);"
    )

    op.execute(
        """
        CREATE TABLE cart_items (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            dish_id TEXT NOT NULL REFERENCES dishes(id),
            restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
            quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 50),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, dish_id)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            operation TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            response_json JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, operation, idempotency_key)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE order_confirmations (
            confirmation_id TEXT PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
            cart_hash TEXT NOT NULL,
            total_amount INTEGER NOT NULL,
            eta_minutes INTEGER NOT NULL,
            delivery_address TEXT NOT NULL,
            requires_high_value_ack BOOLEAN NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            voided_at TIMESTAMPTZ,
            used_at TIMESTAMPTZ,
            created_order_id TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    op.execute("CREATE INDEX idx_confirmations_user ON order_confirmations(user_id);")

    op.execute(
        """
        CREATE TABLE orders (
            id TEXT PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
            confirmation_id TEXT UNIQUE NOT NULL REFERENCES order_confirmations(confirmation_id),
            total_amount INTEGER NOT NULL,
            eta_minutes INTEGER NOT NULL,
            delivery_address TEXT NOT NULL,
            cancelled_at TIMESTAMPTZ,
            placed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    op.execute("CREATE INDEX idx_orders_user_placed ON orders(user_id, placed_at DESC);")

    op.execute(
        """
        CREATE TABLE order_items (
            order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            dish_id TEXT NOT NULL REFERENCES dishes(id),
            dish_name TEXT NOT NULL,
            unit_price INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            PRIMARY KEY (order_id, dish_id)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE chat_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            extra_allergens TEXT[] NOT NULL DEFAULT '{}',
            session_diet TEXT CHECK (session_diet IS NULL OR session_diet IN ('veg','jain','eggetarian','nonveg')),
            session_budget INTEGER CHECK (session_budget IS NULL OR session_budget > 0),
            pending_confirmation_id TEXT,
            high_value_stage INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE chat_messages (
            id BIGSERIAL PRIMARY KEY,
            session_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
            content TEXT NOT NULL,
            tool_name TEXT,
            tool_args JSONB,
            tool_result JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    op.execute("CREATE INDEX idx_chat_messages_session ON chat_messages(session_id, id);")

    op.execute(
        """
        CREATE TABLE guardrail_audit_logs (
            id BIGSERIAL PRIMARY KEY,
            user_id UUID REFERENCES users(id) ON DELETE SET NULL,
            source TEXT NOT NULL CHECK (source IN ('mcp', 'genie', 'rest')),
            action TEXT NOT NULL,
            reason_code TEXT NOT NULL,
            details JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS guardrail_audit_logs;")
    op.execute("DROP TABLE IF EXISTS chat_messages;")
    op.execute("DROP TABLE IF EXISTS chat_sessions;")
    op.execute("DROP TABLE IF EXISTS order_items;")
    op.execute("DROP TABLE IF EXISTS orders;")
    op.execute("DROP TABLE IF EXISTS order_confirmations;")
    op.execute("DROP TABLE IF EXISTS idempotency_keys;")
    op.execute("DROP TABLE IF EXISTS cart_items;")
    op.execute("DROP TABLE IF EXISTS dishes;")
    op.execute("DROP TABLE IF EXISTS restaurants;")
    op.execute("DROP TABLE IF EXISTS api_tokens;")
    op.execute("DROP TABLE IF EXISTS users;")
