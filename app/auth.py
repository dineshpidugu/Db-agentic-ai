import hashlib
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from app.settings import Settings, get_settings
from app.writes import RESERVED_TABLES

# Tables each role may read. "*" means every table.
ROLE_TABLES: dict[str, set[str] | str] = {
    "viewer": {"products", "categories"},
    "analyst": {"products", "categories", "customers", "orders", "order_items"},
    "admin": "*",
}
# Tables each role may insert/update (via the approval-gated write tools).
WRITE_TABLES: dict[str, set[str] | str] = {
    "viewer": set(),
    "analyst": {"products", "customers", "orders", "order_items"},
    "admin": "*",
}
ROLE_MAX_ROWS = {"viewer": 50, "analyst": 200, "admin": 500}


@dataclass(frozen=True)
class Principal:
    role: str
    user: str = ""  # stable id derived from the API key; scopes chat sessions and audit rows

    def allowed_tables(self, all_tables: set[str]) -> set[str]:
        spec = ROLE_TABLES[self.role]
        return set(all_tables) if spec == "*" else {t for t in all_tables if t.lower() in spec}

    def writable_tables(self, all_tables: set[str]) -> set[str]:
        spec = WRITE_TABLES[self.role]
        found = set(all_tables) if spec == "*" else {t for t in all_tables if t.lower() in spec}
        return {t for t in found if t.lower() not in RESERVED_TABLES}

    @property
    def max_rows(self) -> int:
        return ROLE_MAX_ROWS[self.role]


def get_principal(
    x_api_key: str = Header(default=""),
    settings: Settings = Depends(get_settings),
) -> Principal:
    role = settings.key_roles().get(x_api_key)
    if role is None or role not in ROLE_TABLES:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return Principal(role=role, user=hashlib.sha256(x_api_key.encode()).hexdigest()[:12])
