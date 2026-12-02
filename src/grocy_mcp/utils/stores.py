"""Helper for stores, which Grocy calls shopping locations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..client import GrocyClient


def find_store(client: GrocyClient, store_name: str) -> dict[str, Any] | None:
    """The Grocy shopping location named ``store_name``, or None.

    The name matches exactly, ignoring case and surrounding whitespace; there
    is no fuzzy matching, so "REWE" never lands on "REWE City". Of several
    matches the oldest wins.
    """
    key = store_name.strip().casefold()
    hits = [
        s
        for s in client.get("/api/objects/shopping_locations")
        if key and str(s.get("name") or "").strip().casefold() == key
    ]
    return min(hits, key=lambda s: int(s["id"])) if hits else None


def resolve_or_create_store(client: GrocyClient, store_name: str) -> dict[str, Any]:
    """Find the Grocy shopping location named ``store_name`` (see find_store), or create it.

    A new store is created with the trimmed name.

    Returns:
        {id, name, created}: the store's ID and name in Grocy, and whether
        this call created it.
    """
    name = store_name.strip()
    if not name:
        raise ValueError("store_name must not be empty")
    store = find_store(client, name)
    if store is not None:
        return {"id": int(store["id"]), "name": store["name"], "created": False}
    created = client.post("/api/objects/shopping_locations", {"name": name})
    return {"id": int(created["created_object_id"]), "name": name, "created": True}
