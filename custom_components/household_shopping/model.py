"""Business rules for Household Shopping, kept free of Home Assistant imports.

Every public method enforces the rules in docs/REQUIREMENTS.md (rule IDs are
quoted in comments) and raises ShoppingError with a user-readable message when a
request breaks one. The HA layer turns ShoppingError into ServiceValidationError.

All state lives in one JSON-serialisable dict (``self.data``) so persistence is
just "save the dict".
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any
import uuid

from .icons_map import DEFAULT_ICON, guess_icon

STOCK = "stock"
OCCASIONAL = "occasional"
KINDS = (STOCK, OCCASIONAL)

PLANNING = "planning"
SHOPPING = "shopping"

NEEDED = "needed"
GOT = "got"
MISSING = "missing"
ITEM_STATES = (NEEDED, GOT, MISSING)

LOCATIONS = "locations"
AISLES = "aisles"
GROUP_TYPES = (LOCATIONS, AISLES)

OTHER_ID = "other"
MAX_HISTORY = 100
MAX_QTY = 99
MAX_QUICK_SHOPS = 5
REMIND_AHEAD = timedelta(days=14)  # BR-REMIND-01: how far ahead a reminder can be set

MAIN = "main"
QUICK = "quick"

# §5b cash out: one line per shop asking for cash at the checkout.
CASH = "cash"
CASH_NAME = "Cash out"
CASH_ICON = "💵"
CHECKOUT_ID = "checkout"
CHECKOUT_NAME = "Checkout"
MAX_CASH = 1000
DEFAULT_CASH = 100

# §6a payments: card payments from the Up Finance add-on, linked to shops.
PAYMENT_EVENT = "up_finance_transaction"
EVENT_PAYMENT_LINKED = "payment_linked"
PAY_BEFORE = timedelta(minutes=15)  # paying just before "start shopping" was tapped
PAY_AFTER = timedelta(minutes=60)   # tapping "finish" before paying, or a quick top-up shop
PAY_SPAN = timedelta(hours=4)       # a shop left open doesn't collect the next day's groceries
GROCERIES = "groceries"             # Up's category for supermarkets
PAY_SEARCH = 20                     # how many recent shops a payment can link to

IMAGE_SOURCES = ("own", "openfoodfacts", "other")

EVENT_SHOP_FINISHED = "shop_finished"
EVENT_SHOP_REMINDED = "shop_reminded"
EVENT_ITEM_MISSING = "item_missing"

# §3.1 defaults. Aisle order loosely follows a typical Australian supermarket walk.
DEFAULT_LOCATIONS = [
    ("fridge", "Fridge", "🧊"),
    ("freezer", "Freezer", "❄️"),
    ("pantry", "Pantry", "🥫"),
    ("fruit_bowl", "Fruit bowl", "🍎"),
    ("bathroom", "Bathroom", "🛁"),
    ("laundry", "Laundry", "🧺"),
    ("cleaning", "Cleaning", "🧽"),
    (OTHER_ID, "Other", "📦"),
]
DEFAULT_AISLES = [
    ("fruit_veg", "Fruit & Veg", "🥦"),
    ("bakery", "Bakery", "🍞"),
    ("deli", "Deli", "🧀"),
    ("meat_seafood", "Meat & Seafood", "🥩"),
    ("dairy_eggs", "Dairy & Eggs", "🥛"),
    ("pantry", "Pantry", "🥫"),
    ("breakfast", "Breakfast", "🥣"),
    ("snacks", "Snacks & Confectionery", "🍫"),
    ("drinks", "Drinks", "🧃"),
    ("international", "International", "🌮"),
    ("frozen", "Frozen", "🧊"),
    ("health_beauty", "Health & Beauty", "🧴"),
    ("baby", "Baby", "👶"),
    ("pet", "Pet", "🐾"),
    ("cleaning_laundry", "Cleaning & Laundry", "🧽"),
    ("household", "Household", "🏠"),
    (OTHER_ID, "Other", "🛒"),
]


class ShoppingError(Exception):
    """A request that breaks a business rule. The message is shown to the user."""


def check_qty(qty: Any) -> int:
    """BR-QTY-01: a whole number from 1 to 99."""
    if isinstance(qty, float) and qty.is_integer():
        value = int(qty)
    elif isinstance(qty, str) and qty.strip().isdigit():
        value = int(qty)
    elif isinstance(qty, int) and not isinstance(qty, bool):
        value = qty
    else:
        raise ShoppingError("Quantity must be a whole number")
    if not 1 <= value <= MAX_QTY:
        raise ShoppingError(f"Quantity must be between 1 and {MAX_QTY}")
    return value


def check_amount(amount: Any) -> int:
    """BR-CASH-01: whole dollars from 1 to MAX_CASH."""
    if isinstance(amount, float) and amount.is_integer():
        value = int(amount)
    elif isinstance(amount, str) and amount.strip().lstrip("$").isdigit():
        value = int(amount.strip().lstrip("$"))
    elif isinstance(amount, int) and not isinstance(amount, bool):
        value = amount
    else:
        raise ShoppingError("Cash out must be a whole number of dollars")
    if not 1 <= value <= MAX_CASH:
        raise ShoppingError(f"Cash out must be between $1 and ${MAX_CASH}")
    return value


def is_cash(item: dict[str, Any]) -> bool:
    return item.get("type") == CASH


def parse_ts(value: Any) -> datetime | None:
    """An ISO timestamp with a UTC offset, or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else None


def normalise(data: dict[str, Any]) -> dict[str, Any]:
    """Fill fields added in later versions so older stored data keeps working."""
    data.setdefault("quick_shops", [])
    if data.get("shop"):
        data["shop"].setdefault("kind", MAIN)
        data["shop"].setdefault("assignee", None)
    for shop in [data.get("shop") or {}, *data["quick_shops"]]:
        if shop:
            shop.setdefault("remind_at", None)
    for entry in data.get("catalogue", []):
        entry.setdefault("qty", 1)
    for item in (data.get("shop") or {}).get("items", []):
        item.setdefault("qty", 1)
    for record in data.get("history", []):
        for key in ("missing", "got", "not_got"):
            for entry in record.get(key, []):
                entry.setdefault("qty", 1)
    return data


def norm(text: str | None) -> str:
    """Name matching: case-insensitive, extra whitespace ignored (BR-STOCK-01)."""
    return " ".join((text or "").casefold().split())


def clean(text: str | None) -> str:
    return " ".join((text or "").split())


def _new_id() -> str:
    return uuid.uuid4().hex


def default_data() -> dict[str, Any]:
    return {
        LOCATIONS: [{"id": i, "name": n, "icon": ic} for i, n, ic in DEFAULT_LOCATIONS],
        AISLES: [{"id": i, "name": n, "icon": ic} for i, n, ic in DEFAULT_AISLES],
        "catalogue": [],
        "shop": None,
        "quick_shops": [],
        "history": [],
    }


class ShoppingModel:
    """All shopping state and the rules that change it."""

    def __init__(
        self,
        data: dict[str, Any] | None = None,
        *,
        now: Callable[[], datetime],
        fire: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.data = data if data is not None else default_data()
        self._now = now
        self._fire = fire or (lambda event, payload: None)

    def _ts(self) -> str:
        return self._now().isoformat()

    # ================================================================ groups
    # BR-STOCK-04..06: home locations and aisles are editable, ordered lists.

    def groups(self, group_type: str) -> list[dict[str, Any]]:
        if group_type not in GROUP_TYPES:
            raise ShoppingError(f"Unknown group type '{group_type}'")
        return self.data[group_type]

    def group_id(self, group_type: str, ref: str | None) -> str:
        """Resolve a group name or id. None/empty means Other (BR-STOCK-07)."""
        if not clean(ref):
            return OTHER_ID
        for group in self.groups(group_type):
            if group["id"] == ref or norm(group["name"]) == norm(ref):
                return group["id"]
        label = "home location" if group_type == LOCATIONS else "aisle"
        names = ", ".join(g["name"] for g in self.groups(group_type))
        raise ShoppingError(f"Unknown {label} '{ref}'. Choose one of: {names}")

    def group(self, group_type: str, group_id: str) -> dict[str, Any]:
        for group in self.groups(group_type):
            if group["id"] == group_id:
                return group
        return self.group(group_type, OTHER_ID)

    def add_group(self, group_type: str, name: str, icon: str | None = None) -> dict[str, Any]:
        name = clean(name)
        if not name:
            raise ShoppingError("A name is required")
        groups = self.groups(group_type)
        if any(norm(g["name"]) == norm(name) for g in groups):
            raise ShoppingError(f"'{name}' already exists")
        group = {"id": _new_id(), "name": name, "icon": icon or "📦"}
        # New groups go before Other, which always stays last.
        groups.insert(len(groups) - 1, group)
        return group

    def update_group(
        self, group_type: str, ref: str, name: str | None = None, icon: str | None = None
    ) -> None:
        group = self.group(group_type, self.group_id(group_type, ref))
        if name is not None:
            name = clean(name)
            if not name:
                raise ShoppingError("A name is required")
            if any(
                norm(g["name"]) == norm(name) and g is not group
                for g in self.groups(group_type)
            ):
                raise ShoppingError(f"'{name}' already exists")
            group["name"] = name
        if icon is not None:
            group["icon"] = icon

    def remove_group(self, group_type: str, ref: str) -> None:
        """Deleting a group moves its items to Other (BR-STOCK-06)."""
        group_id = self.group_id(group_type, ref)
        if group_id == OTHER_ID:
            raise ShoppingError("'Other' can't be deleted")
        field = "location" if group_type == LOCATIONS else "aisle"
        for item in self.data["catalogue"]:
            if item.get(field) == group_id:
                item[field] = OTHER_ID
        if group_type == AISLES and self.shop:
            for item in self.shop["items"]:
                if item["aisle"] == group_id:
                    item["aisle"] = OTHER_ID
        self.data[group_type] = [g for g in self.groups(group_type) if g["id"] != group_id]

    def order_groups(self, group_type: str, refs: list[str]) -> None:
        """Reorder groups. Unlisted groups keep their relative order; Other stays last."""
        groups = self.groups(group_type)
        ids = [self.group_id(group_type, r) for r in refs]
        by_id = {g["id"]: g for g in groups}
        ordered = [by_id[i] for i in dict.fromkeys(ids) if i != OTHER_ID]
        rest = [g for g in groups if g["id"] not in ids and g["id"] != OTHER_ID]
        self.data[group_type] = ordered + rest + [by_id[OTHER_ID]]

    # ============================================================= catalogue

    @property
    def catalogue(self) -> list[dict[str, Any]]:
        return self.data["catalogue"]

    def find_catalogue(self, ref: str | None) -> dict[str, Any] | None:
        if not ref:
            return None
        wanted = norm(ref)
        return next(
            (c for c in self.catalogue if c["id"] == ref or norm(c["name"]) == wanted),
            None,
        )

    def get_catalogue_item(self, ref: str) -> dict[str, Any]:
        item = self.find_catalogue(ref)
        if item is None:
            raise ShoppingError(f"'{ref}' isn't in the catalogue")
        return item

    def icon_for(self, item: dict[str, Any]) -> str:
        """BR-IMG-02: user icon, else keyword guess, else the aisle's icon."""
        return (
            item.get("icon")
            or guess_icon(item["name"])
            or self.group(AISLES, item.get("aisle") or OTHER_ID).get("icon")
            or DEFAULT_ICON
        )

    def add_catalogue_item(
        self,
        name: str,
        kind: str,
        *,
        location: str | None = None,
        aisle: str | None = None,
        note: str | None = None,
        icon: str | None = None,
        qty: int | None = None,
    ) -> dict[str, Any]:
        name = clean(name)
        if not name:
            raise ShoppingError("A name is required")
        if kind not in KINDS:
            raise ShoppingError(f"Kind must be one of {', '.join(KINDS)}")
        # BR-STOCK-01 / BR-OCC-01: one name, one catalogue entry.
        if existing := self.find_catalogue(name):
            raise ShoppingError(f"'{existing['name']}' is already in the catalogue as {existing['kind']}")
        item = {
            "id": _new_id(),
            "name": name,
            "kind": kind,
            # Occasional items aren't reviewed by location, but keep one if given
            # so promotion (BR-OCC-04) can reuse it.
            "location": self.group_id(LOCATIONS, location),
            "aisle": self.group_id(AISLES, aisle),
            "note": clean(note),
            "icon": icon or None,
            "qty": check_qty(qty) if qty is not None else 1,  # BR-QTY-02 usual amount
            "image": None,
            "created": self._ts(),
        }
        self.catalogue.append(item)
        return item

    def update_catalogue_item(
        self,
        ref: str,
        *,
        name: str | None = None,
        location: str | None = None,
        aisle: str | None = None,
        note: str | None = None,
        icon: str | None = None,
        qty: int | None = None,
    ) -> dict[str, Any]:
        """BR-STOCK-02: changing the catalogue never touches the open shop."""
        item = self.get_catalogue_item(ref)
        if name is not None:
            name = clean(name)
            if not name:
                raise ShoppingError("A name is required")
            other = self.find_catalogue(name)
            if other is not None and other is not item:
                raise ShoppingError(f"'{other['name']}' is already in the catalogue")
            item["name"] = name
        if location is not None:
            item["location"] = self.group_id(LOCATIONS, location)
        if aisle is not None:
            item["aisle"] = self.group_id(AISLES, aisle)
        if note is not None:
            item["note"] = clean(note)
        if icon is not None:
            item["icon"] = icon or None
        if qty is not None:
            item["qty"] = check_qty(qty)
        return item

    def set_kind(self, ref: str, kind: str, location: str | None = None) -> dict[str, Any]:
        """BR-OCC-04: promote to stock (optionally with a location) or demote."""
        item = self.get_catalogue_item(ref)
        if kind not in KINDS:
            raise ShoppingError(f"Kind must be one of {', '.join(KINDS)}")
        item["kind"] = kind
        if location is not None:
            item["location"] = self.group_id(LOCATIONS, location)
        return item

    def remove_catalogue_item(self, ref: str) -> dict[str, Any]:
        """Removes the entry. Shop items keep their name but lose the link."""
        item = self.get_catalogue_item(ref)
        self.data["catalogue"] = [c for c in self.catalogue if c is not item]
        if self.shop:
            for shop_item in self.shop["items"]:
                if shop_item.get("catalogue_id") == item["id"]:
                    shop_item["catalogue_id"] = None
        return item

    def move_catalogue_item(self, ref: str, before: str | None) -> None:
        """Reorder within the catalogue; before=None moves to the end."""
        item = self.get_catalogue_item(ref)
        self.catalogue.remove(item)
        if before is None:
            self.catalogue.append(item)
            return
        anchor = self.get_catalogue_item(before)
        self.catalogue.insert(self.catalogue.index(anchor), item)

    def import_catalogue(self, entries: list[dict[str, Any]]) -> dict[str, list[str]]:
        """BR-STOCK-08 / BR-RCPT-04: bulk upsert by name. All-or-nothing."""
        backup = deepcopy(self.data)
        added: list[str] = []
        updated: list[str] = []
        try:
            for entry in entries:
                name = clean(entry.get("name"))
                fields = {k: entry.get(k) for k in ("location", "aisle", "note", "icon", "qty")}
                if existing := self.find_catalogue(name):
                    self.update_catalogue_item(
                        existing["id"], **{k: v for k, v in fields.items() if v is not None}
                    )
                    if entry.get("kind"):
                        self.set_kind(existing["id"], entry["kind"])
                    updated.append(existing["name"])
                else:
                    self.add_catalogue_item(name, entry.get("kind") or OCCASIONAL, **fields)
                    added.append(name)
        except ShoppingError as err:
            self.data.clear()
            self.data.update(backup)
            raise ShoppingError(f"Import cancelled, nothing changed. {err}") from err
        return {"added": added, "updated": updated}

    def set_image(self, ref: str, image: dict[str, Any] | None, *, force: bool = False) -> None:
        """BR-IMG-05/06. image = {file, source, attribution}. Own photos win."""
        item = self.get_catalogue_item(ref)
        if image is not None:
            if image.get("source") not in IMAGE_SOURCES:
                raise ShoppingError(f"Image source must be one of {', '.join(IMAGE_SOURCES)}")
            current = item.get("image")
            if (
                current
                and current.get("source") == "own"
                and image["source"] != "own"
                and not force
            ):
                raise ShoppingError(f"'{item['name']}' already has your own photo")
        item["image"] = image

    # ================================================================== shop

    @property
    def shop(self) -> dict[str, Any] | None:
        """The main shop (the stock-check one), if open."""
        return self.data["shop"]

    @property
    def quick_shops(self) -> list[dict[str, Any]]:
        return self.data.setdefault("quick_shops", [])

    @property
    def open_shops(self) -> list[dict[str, Any]]:
        return ([self.shop] if self.shop else []) + self.quick_shops

    def _require_shop(self, shop_id: str | None = None) -> dict[str, Any]:
        """Resolve a shop: the given id (main or quick), else the main shop."""
        if shop_id:
            for shop in self.open_shops:
                if shop["id"] == shop_id:
                    return shop
            raise ShoppingError("That shop isn't open any more")
        if self.shop is None:
            raise ShoppingError("There's no shop open. Start a new shop first")
        return self.shop

    def _close(self, shop: dict[str, Any]) -> None:
        if shop is self.shop:
            self.data["shop"] = None
        else:
            self.data["quick_shops"] = [q for q in self.quick_shops if q is not shop]

    def new_shop(self, store: str | None = None) -> dict[str, Any]:
        """BR-SHOP-01: one main shop at a time. BR-SHOP-08: starts empty."""
        if self.shop is not None:
            raise ShoppingError("A shop is already open. Finish or cancel it first")
        self.data["shop"] = {
            "id": _new_id(),
            "kind": MAIN,
            "store": clean(store) or None,
            "state": PLANNING,
            "created": self._ts(),
            "started": None,
            "assignee": None,
            "remind_at": None,
            "items": [],
        }
        return self.shop

    def new_quick_shop(
        self, store: str | None = None, assignee: str | None = None
    ) -> dict[str, Any]:
        """BR-QUICK-01/02: a quick shop opens alongside the main one, straight
        into shopping (no stock check)."""
        if len(self.quick_shops) >= MAX_QUICK_SHOPS:
            raise ShoppingError(f"There are already {MAX_QUICK_SHOPS} quick shops open. Finish one first")
        now = self._ts()
        shop = {
            "id": _new_id(),
            "kind": QUICK,
            "store": clean(store) or None,
            "state": SHOPPING,
            "created": now,
            "started": now,
            "assignee": assignee or None,
            "remind_at": None,
            "items": [],
        }
        self.quick_shops.append(shop)
        return shop

    def assign_shop(self, shop_id: str | None, assignee: str | None) -> dict[str, Any]:
        """BR-ASSIGN-01: who's doing this shop (a person entity id), or nobody."""
        shop = self._require_shop(shop_id)
        shop["assignee"] = assignee or None
        if not shop["assignee"]:
            shop["remind_at"] = None  # BR-REMIND-03: nobody left to remind
        return shop

    def set_reminder(
        self, shop_id: str | None, at: datetime | None, open_path: str | None = None
    ) -> dict[str, Any]:
        """BR-REMIND-01: remind whoever is assigned the shop at a set time; None cancels it."""
        shop = self._require_shop(shop_id)
        if at is None:
            shop["remind_at"] = None
            shop.pop("remind_path", None)
            return shop
        if not shop.get("assignee"):
            raise ShoppingError("Assign someone to this shop first, so the reminder knows who to tell")
        now = self._now()
        if at <= now:
            raise ShoppingError("Pick a time in the future")
        if at > now + REMIND_AHEAD:
            raise ShoppingError("Reminders can be set up to two weeks ahead")
        shop["remind_at"] = at.isoformat()
        shop["remind_path"] = open_path if open_path and open_path.startswith("/") else None
        return shop

    def next_reminder(self) -> datetime | None:
        """When the next reminder is due, across every open shop."""
        times = [t for s in self.open_shops if (t := parse_ts(s.get("remind_at")))]
        return min(times) if times else None

    def take_due_reminders(self) -> list[dict[str, Any]]:
        """BR-REMIND-02: shops whose reminder is due, each cleared so it fires once.

        Returns copies, taken as the reminder fires, so the list sent is current."""
        now = self._now()
        due = []
        for shop in self.open_shops:
            at = parse_ts(shop.get("remind_at"))
            if at and at <= now:
                due.append(deepcopy(shop))
                shop["remind_at"] = None
                shop.pop("remind_path", None)
        return due

    def start_shopping(self, store: str | None = None, shop_id: str | None = None) -> dict[str, Any]:
        """BR-SHOP-03: planning -> shopping, by hand."""
        shop = self._require_shop(shop_id)
        if clean(store):
            shop["store"] = clean(store)
        if shop["state"] == PLANNING:
            shop["state"] = SHOPPING
            shop["started"] = self._ts()
        return shop

    def set_store(self, store: str | None, shop_id: str | None = None) -> dict[str, Any]:
        """BR-SHOP-05: optional store name; blank clears it."""
        shop = self._require_shop(shop_id)
        shop["store"] = clean(store) or None
        return shop

    def cancel_shop(self, shop_id: str | None = None) -> None:
        """BR-SHOP-09: discard an open shop, planning or shopping; no history kept."""
        self._close(self._require_shop(shop_id))

    # -------------------------------------------------------------- history

    def history_page(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """BR-HIST-02/04: finished shops, newest first, a page at a time."""
        newest_first = list(reversed(self.data["history"]))
        return {
            "total": len(newest_first),
            "shops": newest_first[offset : offset + limit],
        }

    def repeat_shop(self, shop_id: str) -> dict[str, Any]:
        """BR-HIST-05: open a new shop with a past shop's items and quantities."""
        record = next((h for h in self.data["history"] if h["id"] == shop_id), None)
        if record is None:
            raise ShoppingError("That shop isn't in the history")
        if self.shop is not None:
            raise ShoppingError("A shop is already open. Finish or cancel it first")
        shop = self.new_shop(record.get("store"))
        for entry in record["got"] + record["missing"] + record["not_got"]:
            # Prefer the catalogue item (it may have been renamed since).
            catalogue = self.find_catalogue(entry.get("catalogue_id"))
            self.add_item(
                catalogue["name"] if catalogue else entry["name"],
                qty=entry.get("qty", 1),
            )
        if cash := record.get("cash_out"):  # BR-CASH-05
            self.add_cash_out(cash["amount"], note=cash.get("note"), shop_id=shop["id"])
        return shop

    def finish_shop(self, shop_id: str | None = None) -> dict[str, Any]:
        """BR-SHOP-04/06/07: close the shop and record the summary."""
        shop = self._require_shop(shop_id)
        if shop["state"] != SHOPPING:
            raise ShoppingError("Shopping hasn't started yet. Start shopping first")

        def entries(state: str) -> list[dict[str, Any]]:
            return [
                # BR-HIST-03, BR-QTY-04
                {"name": i["name"], "qty": i.get("qty", 1), "catalogue_id": i.get("catalogue_id")}
                for i in shop["items"]
                if i["state"] == state and not is_cash(i)
            ]

        cash = next((i for i in shop["items"] if is_cash(i)), None)

        record = {
            "id": shop["id"],
            "kind": shop.get("kind", MAIN),
            "assignee": shop.get("assignee"),
            "store": shop["store"],
            "created": shop["created"],
            "started": shop["started"],
            "finished": self._ts(),
            "missing": entries(MISSING),
            "got": entries(GOT),
            "not_got": entries(NEEDED),
            # BR-CASH-04: what cash was asked for, and whether it was got.
            "cash_out": cash
            and {"amount": cash["amount"], "state": cash["state"], "note": cash.get("note", "")},
            # BR-PAY-02: payments linked while shopping stay with the shop.
            "payments": list(shop.get("payments", [])),
            "planned_store": shop.get("planned_store", shop["store"]),
        }
        self._totals(record)
        history = self.data["history"]
        history.append(record)
        del history[:-MAX_HISTORY]  # BR-HIST-01
        self._close(shop)
        self._fire(EVENT_SHOP_FINISHED, record)
        return record

    # -------------------------------------------------------------- payments

    def _totals(self, record: dict[str, Any]) -> None:
        """BR-PAY-03: what was paid, and how much of it was groceries (not cash out)."""
        payments = record.get("payments") or []
        if not payments:
            record["paid"] = record["groceries"] = None
            return
        paid = round(sum(p["amount"] for p in payments), 2)
        cash = record.get("cash_out") or {}
        cash_got = cash.get("amount", 0) if cash.get("state") == GOT else 0
        record["paid"] = paid
        record["groceries"] = round(paid - cash_got, 2)

    def _store_from_payments(self, target: dict[str, Any]) -> None:
        """BR-PAY-02: the store is where the money went, e.g. "ALDI + Coles".

        What was typed is kept as planned_store, and comes back if every
        payment is unlinked."""
        merchants: list[str] = []
        for p in target.get("payments", []):
            name = clean(p.get("merchant"))
            if name and norm(name) not in {norm(m) for m in merchants}:
                merchants.append(name)
        if "planned_store" not in target:
            target["planned_store"] = target.get("store")
        target["store"] = " + ".join(merchants) if merchants else target.get("planned_store")

    def _payment_targets(self) -> list[dict[str, Any]]:
        return self.open_shops + self.data["history"][-PAY_SEARCH:]

    def _linked(self, target: dict[str, Any], payment: dict[str, Any], *, manual: bool) -> dict[str, Any]:
        entry = {
            "id": payment["id"],
            "amount": payment["amount"],
            "at": payment.get("at"),
            "merchant": payment.get("merchant") or "",
            "status": payment.get("status"),
            "manual": manual,
        }
        target.setdefault("payments", []).append(entry)
        self._store_from_payments(target)
        if "finished" in target:
            self._totals(target)
        self._fire(
            EVENT_PAYMENT_LINKED,
            {"shop_id": target["id"], "store": target.get("store"), "payment": entry,
             "paid": target.get("paid"), "groceries": target.get("groceries")},
        )
        return entry

    def match_payment(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """BR-PAY-01/02: link an Up Finance card payment to the shop it paid for.

        Returns the shop (or history record) it was linked to, or None.
        """
        amount = event.get("amount")
        at = parse_ts(event.get("created_at"))
        pid = event.get("id")
        if not pid or at is None or not isinstance(amount, (int, float)) or amount >= 0:
            return None
        # A payment seen before (e.g. pending -> settled): update it where it is.
        for target in self._payment_targets():
            for entry in target.get("payments", []):
                if entry["id"] == pid:
                    entry["amount"] = round(-amount, 2)
                    entry["status"] = event.get("status")
                    if "finished" in target:
                        self._totals(target)
                    return target
        if event.get("category") != GROCERIES:
            return None
        best: tuple[float, dict[str, Any]] | None = None
        for target in self._payment_targets():
            start = parse_ts(target.get("started") or target.get("created"))
            if start is None or at < start - PAY_BEFORE or at > start + PAY_SPAN:
                continue
            if "finished" in target:
                end = parse_ts(target["finished"])
                if end is None or at > end + PAY_AFTER:
                    continue
                distance = abs((at - min(end, start + PAY_SPAN)).total_seconds())
            elif target.get("state") == SHOPPING:
                distance = abs((at - start).total_seconds())
            else:
                continue
            if best is None or distance < best[0]:
                best = (distance, target)
        if best is None:
            return None
        target = best[1]
        self._linked(
            target,
            {"id": pid, "amount": round(-amount, 2), "at": event.get("created_at"),
             "merchant": event.get("merchant"), "status": event.get("status")},
            manual=False,
        )
        return target

    def _find_shop_or_record(self, shop_id: str) -> dict[str, Any]:
        for target in self.open_shops + self.data["history"]:
            if target["id"] == shop_id:
                return target
        raise ShoppingError("That shop isn't open or in the history")

    def link_payment(
        self,
        shop_id: str,
        amount: float,
        *,
        transaction_id: str | None = None,
        merchant: str | None = None,
    ) -> dict[str, Any]:
        """BR-PAY-04: link a payment by hand, e.g. an online order paid days before."""
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount <= 0:
            raise ShoppingError("A payment needs an amount above $0")
        target = self._find_shop_or_record(shop_id)
        pid = transaction_id or f"manual-{_new_id()}"
        if any(p["id"] == pid for t in self._payment_targets() for p in t.get("payments", [])):
            raise ShoppingError("That payment is already linked to a shop")
        return self._linked(
            target,
            {"id": pid, "amount": round(float(amount), 2), "at": self._ts(), "merchant": clean(merchant)},
            manual=True,
        )

    def unlink_payment(self, shop_id: str, payment_id: str) -> None:
        """BR-PAY-04: take a wrongly linked payment off a shop."""
        target = self._find_shop_or_record(shop_id)
        before = len(target.get("payments", []))
        target["payments"] = [p for p in target.get("payments", []) if p["id"] != payment_id]
        if len(target["payments"]) == before:
            raise ShoppingError("That payment isn't linked to this shop")
        self._store_from_payments(target)
        if "finished" in target:
            self._totals(target)

    # ------------------------------------------------------------ shop items

    def _locate(self, ref: str, shop_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """(shop, item) by item id in any open shop, else by name in the given
        (or main) shop, preferring one that's still needed."""
        for shop in self.open_shops:
            for item in shop["items"]:
                if item["id"] == ref:
                    return shop, item
        shop = self._require_shop(shop_id)
        matches = [i for i in shop["items"] if norm(i["name"]) == norm(ref)]
        if not matches:
            raise ShoppingError(f"'{ref}' isn't on the shop list")
        return shop, next((i for i in matches if i["state"] == NEEDED), matches[0])

    def find_item(self, ref: str, shop_id: str | None = None) -> dict[str, Any]:
        return self._locate(ref, shop_id)[1]

    def add_item(
        self,
        name: str,
        *,
        note: str | None = None,
        aisle: str | None = None,
        qty: int | None = None,
        remember: bool | None = None,
        shop_id: str | None = None,
    ) -> dict[str, Any]:
        """BR-ITEM-01..04. Creates a main shop if none is open (BR-SHOP-02).

        Catalogue items copy their aisle and note. Anything else is a one-off,
        remembered as an occasional item (BR-OCC-02) - except on a quick shop,
        unless asked (BR-QUICK-03).
        """
        name = clean(name)
        if not name:
            raise ShoppingError("A name is required")
        aisle_id = self.group_id(AISLES, aisle) if aisle else None
        qty = check_qty(qty) if qty is not None else None
        if shop_id:
            target = self._require_shop(shop_id)
        else:
            target = self.shop or self.new_shop()
        if remember is None:
            remember = target.get("kind", MAIN) == MAIN
        entry = self.find_catalogue(name)
        if entry is None and remember:
            entry = self.add_catalogue_item(name, OCCASIONAL, aisle=aisle_id, note=note)
        item = {
            "id": _new_id(),
            "name": entry["name"] if entry else name,
            "note": clean(note) if note is not None else (entry or {}).get("note", ""),
            "aisle": aisle_id or (entry or {}).get("aisle") or OTHER_ID,
            "catalogue_id": entry["id"] if entry else None,
            # BR-QTY-02: given amount, else the catalogue's usual amount, else 1.
            "qty": qty or (entry or {}).get("qty") or 1,
            "state": NEEDED,
            "state_at": None,
            "added": self._ts(),
        }
        target["items"].append(item)  # BR-ITEM-02: duplicates allowed
        return item

    def add_items(
        self, entries: list[str | dict[str, Any]], shop_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Add several items; each is a name or {name, qty?, note?, aisle?}."""
        out = []
        for entry in entries:
            if isinstance(entry, str):
                if clean(entry):
                    out.append(self.add_item(entry, shop_id=shop_id))
                continue
            out.append(
                self.add_item(
                    entry.get("name", ""),
                    note=entry.get("note"),
                    aisle=entry.get("aisle"),
                    qty=entry.get("qty"),
                    shop_id=shop_id,
                )
            )
        return out

    def add_cash_out(
        self,
        amount: int | None = None,
        *,
        note: str | None = None,
        shop_id: str | None = None,
    ) -> dict[str, Any]:
        """BR-CASH-01/02: one cash-out line per shop. Asking again updates it.

        Creates a main shop if none is open, like add_item (BR-SHOP-02).
        """
        amount = check_amount(amount) if amount is not None else None
        target = self._require_shop(shop_id) if shop_id else (self.shop or self.new_shop())
        existing = next((i for i in target["items"] if is_cash(i)), None)
        if existing:
            if amount is not None:
                existing["amount"] = amount
            if note is not None:
                existing["note"] = clean(note)
            self.data["cash_amount"] = existing["amount"]
            return existing
        amount = amount or self.data.get("cash_amount") or DEFAULT_CASH
        item = {
            "id": _new_id(),
            "type": CASH,
            "name": CASH_NAME,
            "note": clean(note) if note else "",
            "aisle": CHECKOUT_ID,
            "catalogue_id": None,
            "qty": 1,
            "amount": amount,
            "state": NEEDED,
            "state_at": None,
            "added": self._ts(),
        }
        target["items"].append(item)
        self.data["cash_amount"] = amount  # BR-CASH-02: remembered for next time
        return item

    def update_item(
        self,
        ref: str,
        *,
        name: str | None = None,
        note: str | None = None,
        aisle: str | None = None,
        qty: int | None = None,
        amount: int | None = None,
        shop_id: str | None = None,
    ) -> dict[str, Any]:
        item = self.find_item(ref, shop_id)
        if is_cash(item):
            # BR-CASH-01: cash out has an amount, not a quantity, aisle or new name.
            if qty is not None and qty != 1:
                raise ShoppingError("Cash out has an amount, not a quantity")
            if aisle is not None:
                raise ShoppingError("Cash out always goes at the checkout")
            if amount is not None:
                item["amount"] = check_amount(amount)
                self.data["cash_amount"] = item["amount"]
            if note is not None:
                item["note"] = clean(note)
            return item
        if amount is not None:
            raise ShoppingError("Only cash out has an amount")
        if qty is not None:
            item["qty"] = check_qty(qty)  # BR-QTY-03: the shop's amount only
        if name is not None:
            if not clean(name):
                raise ShoppingError("A name is required")
            item["name"] = clean(name)
        if note is not None:
            item["note"] = clean(note)
        if aisle is not None:
            item["aisle"] = self.group_id(AISLES, aisle)
            # BR-OCC-02: changing the aisle on the list updates the remembered aisle.
            if entry := self.find_catalogue(item.get("catalogue_id")):
                entry["aisle"] = item["aisle"]
        return item

    def set_item_state(self, ref: str, state: str, shop_id: str | None = None) -> dict[str, Any]:
        """BR-ITEM-05/06/07: any state to any state, in planning or shopping."""
        if state not in ITEM_STATES:
            raise ShoppingError(f"State must be one of {', '.join(ITEM_STATES)}")
        shop, item = self._locate(ref, shop_id)
        if item["state"] == state:
            return item
        item["state"] = state
        item["state_at"] = None if state == NEEDED else self._ts()
        if state == MISSING:
            self._fire(
                EVENT_ITEM_MISSING,
                {"item": item["name"], "store": shop["store"], "shop_id": shop["id"]},
            )
        return item

    def remove_item(self, ref: str, shop_id: str | None = None) -> None:
        shop, item = self._locate(ref, shop_id)
        shop["items"].remove(item)

    def remove_items(self, item_ids: list[str]) -> None:
        shop = self._require_shop()
        drop = set(item_ids)
        shop["items"] = [i for i in shop["items"] if i["id"] not in drop]

    def move_item(self, ref: str, after: str | None) -> None:
        """Reorder; after=None moves to the top (matches HA's to-do move API)."""
        shop, item = self._locate(ref)
        shop["items"].remove(item)
        if after is None:
            shop["items"].insert(0, item)
            return
        anchor = self.find_item(after, shop["id"])
        shop["items"].insert(shop["items"].index(anchor) + 1, item)

    def toggle_stock(self, ref: str, on: bool) -> None:
        """BR-ITEM-03: the stock check toggle."""
        entry = self.get_catalogue_item(ref)
        linked = [i for i in (self.shop or {}).get("items", []) if i.get("catalogue_id") == entry["id"]]
        if on:
            if not linked:
                self.add_item(entry["name"])
            return
        if self.shop:
            # Only items still needed are removed; got/missing ones are history.
            self.shop["items"] = [
                i for i in self.shop["items"] if not (i in linked and i["state"] == NEEDED)
            ]

    # ============================================================== queries

    def stock_check(self) -> list[dict[str, Any]]:
        """Stock grouped by home location, in location order (BR-STOCK-04)."""
        on_list = {
            i.get("catalogue_id") for i in (self.shop or {}).get("items", [])
        }
        out = []
        for group in self.groups(LOCATIONS):
            items = [
                {**self.describe_catalogue_item(c), "on_list": c["id"] in on_list}
                for c in self.catalogue
                if c["kind"] == STOCK and c["location"] == group["id"]
            ]
            if items:
                out.append({**group, "items": items})
        return out

    def shop_by_aisle(self, shop_id: str | None = None) -> list[dict[str, Any]]:
        """BR-ITEM-08: items grouped by aisle; done items drop to the bottom."""
        shop = self._require_shop(shop_id)
        out = []
        for group in self.groups(AISLES):
            items = [i for i in shop["items"] if i["aisle"] == group["id"] and not is_cash(i)]
            if items:
                items.sort(key=lambda i: i["state"] != NEEDED)  # stable sort
                out.append({**group, "items": [self.describe_shop_item(i) for i in items]})
        # BR-CASH-03: cash out comes last, under its own Checkout heading.
        cash = [self.describe_shop_item(i) for i in shop["items"] if is_cash(i)]
        if cash:
            out.append({"id": CHECKOUT_ID, "name": CHECKOUT_NAME, "icon": CASH_ICON, "items": cash})
        return out

    def describe_shop(self, shop: dict[str, Any]) -> dict[str, Any]:
        return {
            **shop,
            # Items carry their catalogue details (icon, photo, kind).
            "items": [self.describe_shop_item(i) for i in shop["items"]],
            "by_aisle": self.shop_by_aisle(shop["id"]),
        }

    def describe_catalogue_item(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            **item,
            "icon": self.icon_for(item),
            "icon_custom": bool(item.get("icon")),
            "location_name": self.group(LOCATIONS, item["location"])["name"],
            "aisle_name": self.group(AISLES, item["aisle"])["name"],
        }

    def describe_shop_item(self, item: dict[str, Any]) -> dict[str, Any]:
        if is_cash(item):
            return {**item, "icon": CASH_ICON, "image": None, "kind": CASH, "aisle_name": CHECKOUT_NAME}
        entry = self.find_catalogue(item.get("catalogue_id"))
        return {
            **item,
            "icon": self.icon_for(entry or item),
            "image": (entry or {}).get("image"),
            "kind": (entry or {}).get("kind"),
            "aisle_name": self.group(AISLES, item["aisle"])["name"],
        }

    def snapshot(self) -> dict[str, Any]:
        """Everything a UI needs in one payload."""
        return {
            "locations": self.groups(LOCATIONS),
            "aisles": self.groups(AISLES),
            "catalogue": [self.describe_catalogue_item(c) for c in self.catalogue],
            "stock_check": self.stock_check(),
            "shop": self.describe_shop(self.shop) if self.shop else None,
            # Every open shop: the main one first, then quick shops (BR-QUICK-04).
            "shops": [self.describe_shop(s) for s in self.open_shops],
            "last_shop": self.data["history"][-1] if self.data["history"] else None,
        }
