"""
SQLite data layer using strictly parameterized SQL queries (? placeholders).

No user input is ever concatenated or interpolated into SQL statements.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash    TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    expires_at    INTEGER NOT NULL,
    created_at    INTEGER NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS groups (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    currency      TEXT NOT NULL DEFAULT '₹',
    created_by    TEXT NOT NULL,
    updated_at    INTEGER NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id      TEXT NOT NULL,
    member_name   TEXT NOT NULL,
    user_id       TEXT,
    role          TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin')),
    upi_id        TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (group_id, member_name),
    FOREIGN KEY (group_id) REFERENCES groups (id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id                TEXT PRIMARY KEY,
    group_id          TEXT NOT NULL,
    title             TEXT NOT NULL,
    amount            REAL NOT NULL CHECK (amount > 0),
    category          TEXT NOT NULL DEFAULT 'Other',
    paid_by           TEXT NOT NULL,
    split_mode        TEXT NOT NULL DEFAULT 'equal' CHECK (split_mode IN ('equal', 'exact', 'items')),
    split_among_json  TEXT NOT NULL DEFAULT '[]',
    exact_splits_json TEXT NOT NULL DEFAULT '{}',
    line_items_json   TEXT NOT NULL DEFAULT '[]',
    created_by        TEXT NOT NULL,
    date              TEXT NOT NULL,
    created_at        INTEGER NOT NULL,
    FOREIGN KEY (group_id) REFERENCES groups (id) ON DELETE CASCADE,
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE INDEX IF NOT EXISTS idx_expenses_group_id ON expenses (group_id);

CREATE TABLE IF NOT EXISTS recurring_bills (
    id               TEXT PRIMARY KEY,
    group_id         TEXT NOT NULL,
    title            TEXT NOT NULL,
    amount           REAL NOT NULL CHECK (amount > 0),
    category         TEXT NOT NULL DEFAULT 'Other',
    paid_by          TEXT NOT NULL,
    split_among_json TEXT NOT NULL DEFAULT '[]',
    cycle            TEXT NOT NULL DEFAULT 'monthly' CHECK (cycle IN ('monthly', 'weekly')),
    next_due_date    TEXT NOT NULL,
    created_by       TEXT NOT NULL,
    FOREIGN KEY (group_id) REFERENCES groups (id) ON DELETE CASCADE,
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id            TEXT PRIMARY KEY,
    actor_user_id TEXT,
    actor_role    TEXT NOT NULL DEFAULT 'anonymous',
    action        TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id   TEXT NOT NULL,
    details       TEXT NOT NULL DEFAULT '',
    ip_address    TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_logs (created_at DESC);
"""


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # ------------------------------------------------------------------
    # Audit Logging (append-only)
    # ------------------------------------------------------------------
    def log_audit(
        self,
        actor_user_id: Optional[str],
        actor_role: str,
        action: str,
        resource_type: str,
        resource_id: str,
        details: str = "",
        ip_address: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs
                    (id, actor_user_id, actor_role, action, resource_type, resource_id, details, ip_address, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "aud_" + uuid.uuid4().hex[:16],
                    actor_user_id,
                    actor_role,
                    action[:80],
                    resource_type[:40],
                    resource_id[:80],
                    details[:500],
                    ip_address[:64],
                    int(time.time()),
                ),
            )

    def get_audit_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, actor_user_id, actor_role, action, resource_type, resource_id, details, ip_address, created_at
                FROM audit_logs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Users (never return password_hash in API-facing methods)
    # ------------------------------------------------------------------
    def create_user(self, name: str, email: str, password_hash: str, role: str = "user") -> Dict[str, Any]:
        if role not in ("user", "admin"):
            raise ValueError("Invalid role.")
        now = int(time.time())
        user_id = "usr_" + uuid.uuid4().hex[:16]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, name, email, password_hash, role, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, name, email, password_hash, role, now, now),
            )
        return {
            "id": user_id,
            "name": name,
            "email": email,
            "role": role,
            "created_at": now,
        }

    def get_user_auth_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, name, email, password_hash, role, created_at FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, name, email, role, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_user_password_hash(self, user_id: str, new_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (new_hash, int(time.time()), user_id),
            )

    def update_user_role(self, user_id: str, new_role: str) -> Optional[Dict[str, Any]]:
        if new_role not in ("user", "admin"):
            raise ValueError("Invalid role.")
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
                (new_role, int(time.time()), user_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT id, name, email, role, created_at, updated_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_users(self, limit: int = 200) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, name, email, role, created_at, updated_at FROM users ORDER BY created_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def has_any_admin(self) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # Sessions (hashed opaque tokens)
    # ------------------------------------------------------------------
    def create_session(self, token_hash: str, user_id: str, ttl_seconds: int) -> int:
        now = int(time.time())
        expires_at = now + ttl_seconds
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, expires_at, now),
            )
        return expires_at

    def get_session_user(self, token_hash: str) -> Optional[Dict[str, Any]]:
        now = int(time.time())
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.name, u.email, u.role, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (token_hash, now),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    # ------------------------------------------------------------------
    # Groups, Members, Expenses & Recurring Bills
    # ------------------------------------------------------------------
    def create_group(
        self,
        group_id: str,
        name: str,
        currency: str,
        creator_user: Dict[str, Any],
        initial_members: List[str],
    ) -> Dict[str, Any]:
        now = int(time.time())
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO groups (id, name, currency, created_by, updated_at) VALUES (?, ?, ?, ?, ?)",
                (group_id, name, currency, creator_user["id"], now),
            )
            seen = set()
            # Creator is always added as group admin
            creator_member = creator_user["name"]
            conn.execute(
                """
                INSERT INTO group_members (group_id, member_name, user_id, role, upi_id, email)
                VALUES (?, ?, ?, 'admin', '', ?)
                """,
                (group_id, creator_member, creator_user["id"], creator_user["email"]),
            )
            seen.add(creator_member.lower())
            for member in initial_members:
                if member.lower() not in seen:
                    seen.add(member.lower())
                    conn.execute(
                        """
                        INSERT INTO group_members (group_id, member_name, user_id, role, upi_id, email)
                        VALUES (?, ?, NULL, 'member', '', '')
                        """,
                        (group_id, member),
                    )
        group = self.get_group_full(group_id)
        assert group is not None
        return group

    def get_group_member_role(self, group_id: str, user_id: str) -> Optional[str]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT role FROM group_members
                WHERE group_id = ? AND user_id = ?
                ORDER BY CASE WHEN role = 'admin' THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (group_id, user_id),
            ).fetchone()
        return row["role"] if row else None

    def list_groups_for_user(self, user_id: str, is_global_admin: bool) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if is_global_admin:
                rows = conn.execute(
                    "SELECT id, name, currency, created_by, updated_at FROM groups ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT DISTINCT g.id, g.name, g.currency, g.created_by, g.updated_at
                    FROM groups g
                    JOIN group_members gm ON gm.group_id = g.id
                    WHERE gm.user_id = ? OR g.created_by = ?
                    ORDER BY g.updated_at DESC
                    """,
                    (user_id, user_id),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_group_full(self, group_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            g = conn.execute(
                "SELECT id, name, currency, created_by, updated_at FROM groups WHERE id = ?",
                (group_id,),
            ).fetchone()
            if not g:
                return None

            member_rows = conn.execute(
                "SELECT member_name, user_id, role, upi_id, email FROM group_members WHERE group_id = ? ORDER BY rowid ASC",
                (group_id,),
            ).fetchall()

            expense_rows = conn.execute(
                """
                SELECT id, title, amount, category, paid_by, split_mode, split_among_json,
                       exact_splits_json, line_items_json, created_by, date, created_at
                FROM expenses WHERE group_id = ? ORDER BY created_at DESC
                """,
                (group_id,),
            ).fetchall()

            recurring_rows = conn.execute(
                """
                SELECT id, title, amount, category, paid_by, split_among_json, cycle, next_due_date, created_by
                FROM recurring_bills WHERE group_id = ? ORDER BY next_due_date ASC
                """,
                (group_id,),
            ).fetchall()

        members: List[str] = []
        member_profiles: Dict[str, Dict[str, Any]] = {}
        for m in member_rows:
            members.append(m["member_name"])
            member_profiles[m["member_name"]] = {
                "userId": m["user_id"],
                "role": m["role"],
                "upiId": m["upi_id"],
                "email": m["email"],
            }

        expenses = [
            {
                "id": e["id"],
                "title": e["title"],
                "amount": e["amount"],
                "category": e["category"],
                "paidBy": e["paid_by"],
                "splitMode": e["split_mode"],
                "splitAmong": json.loads(e["split_among_json"]),
                "exactSplits": json.loads(e["exact_splits_json"]),
                "lineItems": json.loads(e["line_items_json"]),
                "createdBy": e["created_by"],
                "date": e["date"],
                "createdAt": e["created_at"],
            }
            for e in expense_rows
        ]

        recurring = [
            {
                "id": r["id"],
                "title": r["title"],
                "amount": r["amount"],
                "category": r["category"],
                "paidBy": r["paid_by"],
                "splitAmong": json.loads(r["split_among_json"]),
                "cycle": r["cycle"],
                "nextDueDate": r["next_due_date"],
                "createdBy": r["created_by"],
            }
            for r in recurring_rows
        ]

        return {
            "id": g["id"],
            "name": g["name"],
            "currency": g["currency"],
            "createdBy": g["created_by"],
            "updatedAt": g["updated_at"],
            "members": members,
            "memberProfiles": member_profiles,
            "expenses": expenses,
            "recurringBills": recurring,
        }

    def update_group_settings(self, group_id: str, name: Optional[str], currency: Optional[str]) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT name, currency FROM groups WHERE id = ?", (group_id,)).fetchone()
            if not row:
                return False
            new_name = name if name is not None else row["name"]
            new_currency = currency if currency is not None else row["currency"]
            conn.execute(
                "UPDATE groups SET name = ?, currency = ?, updated_at = ? WHERE id = ?",
                (new_name, new_currency, int(time.time()), group_id),
            )
        return True

    def add_group_member(
        self,
        group_id: str,
        member_name: str,
        role: str = "member",
        upi_id: str = "",
        email: str = "",
        user_id: Optional[str] = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO group_members (group_id, member_name, user_id, role, upi_id, email)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (group_id, member_name, user_id, role, upi_id, email),
            )
            conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (int(time.time()), group_id))

    def get_group_member(self, group_id: str, member_name: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT group_id, member_name, user_id, role, upi_id, email FROM group_members WHERE group_id = ? AND member_name = ?",
                (group_id, member_name),
            ).fetchone()
        return dict(row) if row else None

    def update_group_member(
        self,
        group_id: str,
        member_name: str,
        upi_id: Optional[str] = None,
        role: Optional[str] = None,
    ) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT upi_id, role FROM group_members WHERE group_id = ? AND member_name = ?",
                (group_id, member_name),
            ).fetchone()
            if not row:
                return False
            new_upi = upi_id if upi_id is not None else row["upi_id"]
            new_role = role if role is not None else row["role"]
            conn.execute(
                "UPDATE group_members SET upi_id = ?, role = ? WHERE group_id = ? AND member_name = ?",
                (new_upi, new_role, group_id, member_name),
            )
            conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (int(time.time()), group_id))
        return True

    def remove_group_member(self, group_id: str, member_name: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM group_members WHERE group_id = ? AND member_name = ?",
                (group_id, member_name),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (int(time.time()), group_id))
                return True
        return False

    def add_expense(
        self,
        group_id: str,
        title: str,
        amount: float,
        category: str,
        paid_by: str,
        split_mode: str,
        split_among: List[str],
        exact_splits: Dict[str, float],
        line_items: List[Dict[str, Any]],
        created_by: str,
        date_str: str,
    ) -> Dict[str, Any]:
        """Expenses are immutable financial records (no update/delete methods)."""
        exp_id = "exp_" + uuid.uuid4().hex[:16]
        now = int(time.time())
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO expenses
                    (id, group_id, title, amount, category, paid_by, split_mode,
                     split_among_json, exact_splits_json, line_items_json, created_by, date, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    exp_id,
                    group_id,
                    title,
                    amount,
                    category,
                    paid_by,
                    split_mode,
                    json.dumps(split_among),
                    json.dumps(exact_splits),
                    json.dumps(line_items),
                    created_by,
                    date_str,
                    now,
                ),
            )
            conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (now, group_id))
        return {
            "id": exp_id,
            "title": title,
            "amount": amount,
            "category": category,
            "paidBy": paid_by,
            "splitMode": split_mode,
            "splitAmong": split_among,
            "exactSplits": exact_splits,
            "lineItems": line_items,
            "createdBy": created_by,
            "date": date_str,
            "createdAt": now,
        }

    def add_recurring_bill(
        self,
        group_id: str,
        title: str,
        amount: float,
        category: str,
        paid_by: str,
        split_among: List[str],
        cycle: str,
        next_due_date: str,
        created_by: str,
    ) -> Dict[str, Any]:
        bill_id = "rec_" + uuid.uuid4().hex[:16]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO recurring_bills
                    (id, group_id, title, amount, category, paid_by, split_among_json, cycle, next_due_date, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bill_id,
                    group_id,
                    title,
                    amount,
                    category,
                    paid_by,
                    json.dumps(split_among),
                    cycle,
                    next_due_date,
                    created_by,
                ),
            )
            conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (int(time.time()), group_id))
        return {
            "id": bill_id,
            "title": title,
            "amount": amount,
            "category": category,
            "paidBy": paid_by,
            "splitAmong": split_among,
            "cycle": cycle,
            "nextDueDate": next_due_date,
            "createdBy": created_by,
        }

    def get_recurring_bill(self, group_id: str, bill_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, group_id, title, amount, category, paid_by, split_among_json, cycle, next_due_date, created_by
                FROM recurring_bills WHERE group_id = ? AND id = ?
                """,
                (group_id, bill_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["split_among"] = json.loads(d.pop("split_among_json"))
        return d

    def update_recurring_due_date(self, group_id: str, bill_id: str, next_due_date: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE recurring_bills SET next_due_date = ? WHERE group_id = ? AND id = ?",
                (next_due_date, group_id, bill_id),
            )
            conn.execute("UPDATE groups SET updated_at = ? WHERE id = ?", (int(time.time()), group_id))
