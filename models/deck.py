# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import UserError


class CardDeckDeckMarketplace(models.Model):
    _inherit = "carddecks.deck"

    marketplace_for_sale = fields.Boolean(string="For Sale", default=False)
    marketplace_price = fields.Float(string="Marketplace Price", digits="Product Price")
    marketplace_currency_id = fields.Many2one(
        "res.currency",
        string="Marketplace Currency",
        default=lambda self: self.env.ref("base.EUR"),
    )
    marketplace_commission_percent = fields.Float(
        string="Commission (%)",
        help="If set, overrides the global commission percent for this deck.",
    )
    marketplace_active = fields.Boolean(string="Marketplace Active", default=True)

    marketplace_is_available = fields.Boolean(
        string="Marketplace Available",
        compute="_compute_marketplace_is_available",
        store=True,
    )

    # --- Phase 1: sale for credits (alongside the euro/Stripe path) ---
    marketplace_for_sale_credits = fields.Boolean(
        string="For Sale (Credits)", default=False,
        help="Sell this deck for AI credits. Only premium creators can sell.",
    )
    marketplace_price_credits = fields.Selection(
        [("50", "50"), ("100", "100"), ("200", "200"),
         ("300", "300"), ("500", "500")],
        string="Price (Credits)",
    )
    marketplace_credits_available = fields.Boolean(
        string="Available for Credits",
        compute="_compute_marketplace_credits_available",
        store=True,
        help="Deck is listed for credits (public + approved + price set). "
             "Actual selling also requires the creator to be premium; "
             "see marketplace_credits_sellable().",
    )
    marketplace_sales_count = fields.Integer(
        string="Marketplace Sales", compute="_compute_marketplace_sales_count",
    )
    # Listing status to restore when the deck is taken off sale.
    # ``listing_status`` itself lives in carddecks_game_premium (pulled in
    # via carddecks_ai); while a sale checkbox is on it is forced to
    # "for_sale" ("À venda") by create()/write() below.
    marketplace_previous_listing_status = fields.Selection(
        [("private", "Private"), ("unlisted", "Unlisted"),
         ("listed_free", "Listed (Free)"),
         ("listed_premium", "Listed (Premium)")],
        string="Listing Status Before Sale", copy=False,
        help="Restored automatically when the deck is removed from sale.",
    )

    # ------------------------------------------------------------------
    # Keep listing_status in sync with the "Put on sale" checkboxes:
    # ticking either sale box (credits or euros, backend or website)
    # sets the status to "À venda" (for_sale); unticking the last one
    # restores the status the deck had before it went on sale.
    # Buyers' entitlements are untouched either way.
    # ------------------------------------------------------------------
    def _marketplace_fallback_listing_status(self, vals=None):
        vals = vals or {}
        is_public = vals.get("is_public", getattr(self, "is_public", False))
        deck_type = vals.get("deck_type", getattr(self, "deck_type", False))
        if not is_public:
            creator = getattr(self, "creator_user_id", False) or self.env.user
            if hasattr(self, "_creator_is_free") and self._creator_is_free(creator):
                return "unlisted"
            return "private"
        if deck_type == "premium":
            return "listed_premium"
        return "listed_free"

    def _marketplace_sync_vals(self, vals, creating=False):
        """Return a copy of vals with listing_status synced to sale flags."""
        if "listing_status" not in self._fields:
            return vals
        vals = dict(vals)
        was_on_sale = bool(
            not creating and (self.marketplace_for_sale_credits
                              or self.marketplace_for_sale))
        credits = vals.get("marketplace_for_sale_credits",
                           False if creating
                           else self.marketplace_for_sale_credits)
        euros = vals.get("marketplace_for_sale",
                         False if creating else self.marketplace_for_sale)
        on_sale = bool(credits or euros)
        explicit = vals.get("listing_status")
        # A Free creator (e.g. premium expired) can only go back to
        # Listed (Free)/Unlisted when a sale is withdrawn.
        creator = self.creator_user_id if not creating else self.env.user
        creator_is_free = (
            hasattr(self, "_creator_is_free")
            and self._creator_is_free(creator))
        previous = (False if creating
                    else self.marketplace_previous_listing_status)
        if explicit == "for_sale" and not on_sale:
            # Editor listing status alone must not leave a priced
            # credits deck in Free mode: activate the credits sale.
            price_credits = vals.get(
                "marketplace_price_credits",
                False if creating else self.marketplace_price_credits)
            if price_credits:
                vals["marketplace_for_sale_credits"] = True
                on_sale = True
        if on_sale:
            # Remember where to go back to: an explicit non-sale status
            # in the same write wins, then the stored previous status,
            # then the current status, then a sensible fallback.
            if explicit and explicit != "for_sale":
                previous = explicit
            elif not previous:
                current = False if creating else self.listing_status
                previous = (current if current and current != "for_sale"
                            else self._marketplace_fallback_listing_status(vals))
            if creator_is_free and previous not in (
                    "listed_free", "unlisted"):
                previous = self._marketplace_fallback_listing_status(vals)
                if previous not in ("listed_free", "unlisted"):
                    previous = "unlisted"
            vals["marketplace_previous_listing_status"] = previous
            vals["listing_status"] = "for_sale"
        elif was_on_sale:
            # Last sale box unticked: restore previous status (an
            # explicit non-sale status in the same write wins).
            restored = (
                explicit if explicit and explicit != "for_sale"
                else previous
                or self._marketplace_fallback_listing_status(vals))
            if creator_is_free and restored not in (
                    "listed_free", "unlisted"):
                restored = self._marketplace_fallback_listing_status(vals)
                if restored not in ("listed_free", "unlisted"):
                    restored = "unlisted"
            vals["listing_status"] = restored
            vals["marketplace_previous_listing_status"] = False
        return vals

    def _marketplace_validate_prices(self, vals, creating=False):
        """A deck put on sale must have a price (existing rule)."""
        sale_fields = {"marketplace_for_sale_credits",
                       "marketplace_price_credits",
                       "marketplace_for_sale", "marketplace_price"}
        if not sale_fields.intersection(vals):
            return
        credits = vals.get("marketplace_for_sale_credits",
                           False if creating
                           else self.marketplace_for_sale_credits)
        price_credits = vals.get(
            "marketplace_price_credits",
            False if creating else self.marketplace_price_credits)
        euros = vals.get("marketplace_for_sale",
                         False if creating else self.marketplace_for_sale)
        price = vals.get("marketplace_price",
                         0.0 if creating else self.marketplace_price)
        lang_en = (self.env.context.get("lang") or "").startswith("en")
        if credits and not price_credits:
            raise UserError(
                "Choose a credit price before putting the deck on sale."
                if lang_en else
                "Escolhe um preço em créditos antes de pôr o baralho "
                "à venda.")
        if euros and not (price or 0.0) > 0.0:
            raise UserError(
                "Set a price above zero before putting the deck on sale."
                if lang_en else
                "Define um preço acima de zero antes de pôr o baralho "
                "à venda.")

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for vals in vals_list:
            self._marketplace_validate_prices(vals, creating=True)
            prepared.append(self._marketplace_sync_vals(vals, creating=True))
        return super().create(prepared)

    def write(self, vals):
        relevant = {"marketplace_for_sale_credits", "marketplace_for_sale",
                    "marketplace_price_credits", "marketplace_price",
                    "listing_status"}
        if not relevant.intersection(vals):
            return super().write(vals)
        for deck in self:
            deck._marketplace_validate_prices(vals)
            synced = deck._marketplace_sync_vals(vals)
            super(CardDeckDeckMarketplace, deck).write(synced)
        return True

    @api.depends("marketplace_for_sale", "marketplace_active", "is_public", "approval_status", "marketplace_price")
    def _compute_marketplace_is_available(self):
        for deck in self:
            deck.marketplace_is_available = bool(
                deck.marketplace_for_sale
                and deck.marketplace_active
                and deck.is_public
                and deck.approval_status == "approved"
                and (deck.marketplace_price or 0.0) > 0.0
            )

    @api.depends("marketplace_for_sale_credits", "marketplace_active",
                 "is_public", "approval_status", "marketplace_price_credits")
    def _compute_marketplace_credits_available(self):
        for deck in self:
            deck.marketplace_credits_available = bool(
                deck.marketplace_for_sale_credits
                and deck.marketplace_active
                and deck.is_public
                and deck.approval_status == "approved"
                and deck.marketplace_price_credits
            )

    def _compute_marketplace_sales_count(self):
        # Defensive: this compute runs on the public deck listing;
        # a failure here must not turn /decks into a 500.
        try:
            Purchase = self.env["carddecks_marketplace.purchase"].sudo()
            for deck in self:
                deck.marketplace_sales_count = Purchase.search_count([
                    ("deck_id", "=", deck.id), ("state", "=", "succeeded"),
                ])
        except Exception:
            for deck in self:
                deck.marketplace_sales_count = 0

    def marketplace_has_buyers(self):
        """True if anyone bought this deck (credits or euros).

        A succeeded purchase or an active entitlement counts.
        Failed/cancelled/refunded/processing purchases do not block
        deletion (abandoned euro checkouts leave processing records),
        unless an active entitlement still exists.
        """
        self.ensure_one()
        Purchase = self.env["carddecks_marketplace.purchase"].sudo()
        if Purchase.search_count([
                ("deck_id", "=", self.id), ("state", "=", "succeeded")]):
            return True
        Entitlement = self.env["carddecks_marketplace.entitlement"].sudo()
        return bool(Entitlement.search_count([
            ("deck_id", "=", self.id), ("active", "=", True)]))

    def unlink(self):
        # A bought deck must never disappear under its buyers:
        # block every deletion path (website, My Decks, backend).
        for deck in self:
            if deck.marketplace_has_buyers():
                lang_en = (self.env.context.get("lang") or "").startswith("en")
                raise UserError(
                    "This deck has already been bought and cannot be "
                    "deleted. You can unlist it so it is no longer "
                    "for sale; buyers keep their access."
                    if lang_en else
                    "Este baralho já foi comprado e não pode ser "
                    "apagado. Podes retirá-lo da venda; quem comprou "
                    "mantém o acesso.")
        return super().unlink()

    def marketplace_is_for_sale(self):
        """Sale state wins over deck_type/listing plan.

        Any explicit sale signal counts, even when the deck is not
        currently sellable (missing price, not public/approved, or
        seller premium expired): non-buyers must not fall back to
        Free/Try Out/Premium access or PDF download.
        """
        self.ensure_one()
        return bool(
            getattr(self, "listing_status", False) == "for_sale"
            or self.marketplace_for_sale_credits
            or self.marketplace_for_sale)

    def marketplace_credits_price(self):
        self.ensure_one()
        return int(self.marketplace_price_credits or 0)

    def marketplace_seller_is_premium(self):
        """Only premium creators may sell (phase 1 decision, 29 Dec 2026)."""
        self.ensure_one()
        if not self.creator_user_id:
            return False
        # Legacy/platform decks are created by OdooBot/admin: the
        # platform itself may sell them without a premium subscription.
        if self.creator_user_id.has_group("base.group_system"):
            return True
        try:
            plan = self.env["user.subscription"].sudo(
            ).get_effective_plan_type(self.creator_user_id.id)
        except Exception:
            return False
        return plan == "premium"

    def marketplace_credits_sellable(self):
        """Listed for credits AND creator currently premium.

        If the creator's premium expires, sales are suspended (this
        returns False) while existing buyers keep their entitlement.
        """
        self.ensure_one()
        return bool(self.marketplace_credits_available
                    and self.marketplace_seller_is_premium())

    def marketplace_user_owns(self, user):
        self.ensure_one()
        return self._marketplace_user_has_entitlement(user)

    def _marketplace_user_has_entitlement(self, user):
        self.ensure_one()
        if not user or user._is_public():
            return False
        try:
            return bool(
                self.env["carddecks_marketplace.entitlement"]
                .sudo()
                .search_count([("deck_id", "=", self.id), ("user_id", "=", user.id), ("active", "=", True)])
            )
        except Exception:
            return False

    def can_user_access(self, user=None):
        """
        Extends subscription_plans' access control:
        - if deck is being sold on marketplace, access requires entitlement (or creator/admin)
        - otherwise, fall back to original subscription logic
        """
        self.ensure_one()
        user = user or self.env.user

        if self.marketplace_is_for_sale():
            if user._is_public():
                return False
            if self.creator_user_id and self.creator_user_id.id == user.id:
                return True
            if user.has_group("base.group_system"):
                return True
            return self._marketplace_user_has_entitlement(user)

        return super().can_user_access(user=user)

    def can_user_play(self, user=None):
        self.ensure_one()
        user = user or self.env.user
        if self.is_deck_owner(user):
            return True
        # Free/try-out decks should remain playable when access is granted.
        # Only enforce approval gating for premium decks.
        if getattr(self, "deck_type", None) in ("free", "try_out"):
            return self.can_user_access(user)
        return self.can_user_access(user) and self.approval_status == "approved"

    @api.model
    def get_accessible_decks(self, user=None, deck_type=None, limit=None):
        """
        Extend subscription_plans filtering so that any authenticated user (free or premium)
        can browse marketplace decks that are available for sale.
        """
        user = user or self.env.user
        decks = super().get_accessible_decks(user=user, deck_type=deck_type, limit=limit)

        # Marketplace decks are browsable by everyone, including signed-out
        # visitors (price badge visible; buying requires an account).
        marketplace_domain = [
            ("is_public", "=", True),
            "|", "|", "|",
            ("marketplace_is_available", "=", True),
            ("marketplace_credits_available", "=", True),
            ("marketplace_for_sale_credits", "=", True),
            ("marketplace_for_sale", "=", True),
        ]
        if "listing_status" in self._fields:
            marketplace_domain = [
                ("is_public", "=", True),
                "|", "|", "|", "|",
                ("marketplace_is_available", "=", True),
                ("marketplace_credits_available", "=", True),
                ("marketplace_for_sale_credits", "=", True),
                ("marketplace_for_sale", "=", True),
                ("listing_status", "=", "for_sale"),
            ]
        marketplace_decks = self.search(marketplace_domain, order="play_count desc")
        decks = (decks | marketplace_decks)

        if limit:
            return decks[: int(limit)]
        return decks

