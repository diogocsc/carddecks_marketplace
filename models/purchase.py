# -*- coding: utf-8 -*-

import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Phase 1 (credits) constants — decisions of 29 Dec 2026.
CREDITS_COMMISSION_PERCENT = 20.0
PREMIUM_EXCHANGE_CREDITS_PER_MONTH = 700
PREMIUM_EXCHANGE_MAX_MONTHS = 3


class DeckPurchase(models.Model):
    _name = "carddecks_marketplace.purchase"
    _description = "Deck Purchase"
    _order = "create_date desc"

    deck_id = fields.Many2one("carddecks.deck", required=True, ondelete="cascade", index=True)
    buyer_user_id = fields.Many2one("res.users", required=True, ondelete="cascade", index=True)
    seller_user_id = fields.Many2one("res.users", required=True, ondelete="restrict", index=True)

    payment_method = fields.Selection(
        [("stripe", "Stripe (money)"), ("credits", "Credits")],
        default="stripe", required=True, index=True,
    )

    currency_id = fields.Many2one("res.currency", required=True)
    amount_total = fields.Float(digits="Product Price", required=True)
    amount_commission = fields.Float(digits="Product Price", required=True)
    amount_seller = fields.Float(digits="Product Price", required=True)
    commission_percent = fields.Float(required=True)

    # Credits path (phase 1): amounts in credits, 20% commission destroyed.
    price_credits = fields.Integer(string="Price (Credits)")
    commission_credits = fields.Integer(string="Commission (Credits)")
    seller_credits = fields.Integer(string="Seller Receives (Credits)")

    stripe_payment_intent_id = fields.Char(index=True)

    state = fields.Selection(
        [
            ("requires_payment", "Requires Payment"),
            ("processing", "Processing"),
            ("succeeded", "Succeeded"),
            ("failed", "Failed"),
            ("refunded", "Refunded"),
            ("cancelled", "Cancelled"),
        ],
        default="requires_payment",
        required=True,
        index=True,
    )

    @api.model
    def find_by_intent(self, payment_intent_id):
        return self.search([("stripe_payment_intent_id", "=", payment_intent_id)], limit=1)

    @api.model
    def credits_split(self, price):
        """Split a credits price into platform commission / seller net.

        Single source of truth for the credits commission, used both
        when charging and when showing the split on the buy
        confirmation page.
        """
        commission = int(price * CREDITS_COMMISSION_PERCENT / 100.0)
        return {
            "commission_percent": CREDITS_COMMISSION_PERCENT,
            "seller_percent": 100.0 - CREDITS_COMMISSION_PERCENT,
            "commission_credits": commission,
            "seller_credits": price - commission,
        }

    # ------------------------------------------------------------------
    # Phase 1: buy a deck with credits
    # ------------------------------------------------------------------
    @api.model
    def buy_with_credits(self, deck, buyer):
        """Transactional credit purchase. Returns the purchase record.

        Debit buyer -> purchase + entitlement -> credit seller net of the
        20% platform commission (destroyed). Any failure rolls the whole
        thing back via savepoint, so nobody is debited for a failed buy.
        Credits are not money: no refunds except admin/manual (terms).
        """
        lang_en = (self.env.context.get("lang") or "").startswith("en")

        def err(pt, en):
            return UserError(en if lang_en else pt)

        if not buyer or buyer._is_public():
            raise err("Entra na tua conta para comprar.",
                      "Sign in to buy this deck.")
        if not deck.marketplace_credits_sellable():
            raise err("Este baralho não está à venda neste momento.",
                      "This deck is not for sale right now.")
        seller = deck.creator_user_id
        if not seller:
            raise err("Este baralho não tem um vendedor associado.",
                      "This deck has no seller associated with it.")
        if seller.id == buyer.id or buyer.has_group("base.group_system"):
            raise err("Este baralho já é teu.", "This deck is already yours.")
        if deck.marketplace_user_owns(buyer):
            raise err("Já compraste este baralho.",
                      "You already bought this deck.")

        price = deck.marketplace_credits_price()
        if price <= 0:
            raise err("Este baralho não tem um preço válido.",
                      "This deck does not have a valid price.")
        split = self.credits_split(price)
        commission = split["commission_credits"]
        seller_net = split["seller_credits"]

        Account = self.env["carddecks.ai.credit.account"].sudo()
        try:
            buyer_account = Account.get_or_create(buyer)
        except Exception:
            _logger.exception("Credit account failed for buyer %s", buyer.id)
            raise err("Não foi possível aceder à tua conta de créditos. "
                      "Compra um pack de créditos e tenta outra vez.",
                      "Could not access your credit account. "
                      "Buy a credit pack and try again.")
        if (buyer_account.balance or 0) < price:
            raise err(
                "Créditos insuficientes (saldo %d, precisas de %d). "
                "Compra um pack de créditos e tenta outra vez."
                % (buyer_account.balance, price),
                "Not enough credits (balance %d, needed %d). "
                "Buy a credit pack and try again."
                % (buyer_account.balance, price))

        with self.env.cr.savepoint():
            purchase = self.sudo().create({
                "deck_id": deck.id,
                "buyer_user_id": buyer.id,
                "seller_user_id": seller.id,
                "payment_method": "credits",
                "currency_id": self.env.company.currency_id.id,
                "amount_total": 0.0,
                "amount_commission": 0.0,
                "amount_seller": 0.0,
                "commission_percent": CREDITS_COMMISSION_PERCENT,
                "price_credits": price,
                "commission_credits": commission,
                "seller_credits": seller_net,
                "state": "processing",
            })
            buyer_account.debit(price, "marketplace_buy:%d" % purchase.id)
            self.env["carddecks_marketplace.entitlement"].sudo().create({
                "deck_id": deck.id,
                "user_id": buyer.id,
                "purchase_id": purchase.id,
                "active": True,
            })
            Account.get_or_create(seller).credit(
                seller_net, "marketplace_sale:%d" % purchase.id)
            purchase.write({"state": "succeeded"})

        self._notify_seller_sale(purchase)
        return purchase

    def _notify_seller_sale(self, purchase):
        seller = purchase.seller_user_id
        if not seller or not seller.email:
            return
        lang_en = (seller.lang or "").startswith("en")
        if lang_en:
            subject = "You sold a deck: %s" % purchase.deck_id.name
            body = ("<p>Good news! <strong>%s</strong> was bought for "
                    "%d credits. After the 20%% platform commission, "
                    "<strong>%d credits</strong> were added to your "
                    "balance.</p><p>You can spend them on AI generation, "
                    "other decks, or exchange 700 credits for 1 month "
                    "of premium.</p>") % (
                        purchase.deck_id.name, purchase.price_credits,
                        purchase.seller_credits)
        else:
            subject = "Vendeste um baralho: %s" % purchase.deck_id.name
            body = ("<p>Boa notícia! O baralho <strong>%s</strong> foi "
                    "comprado por %d créditos. Depois da comissão de "
                    "20%% da plataforma, <strong>%d créditos</strong> "
                    "foram adicionados ao teu saldo.</p><p>Podes gastá-los "
                    "em geração com IA, noutros baralhos, ou trocar 700 "
                    "créditos por 1 mês premium.</p>") % (
                        purchase.deck_id.name, purchase.price_credits,
                        purchase.seller_credits)
        try:
            self.env["mail.mail"].sudo().create({
                "subject": subject,
                "body_html": body,
                "email_to": seller.email,
            }).send()
        except Exception:
            _logger.exception("Marketplace sale email failed")

    # ------------------------------------------------------------------
    # Phase 1: exchange credits for premium months
    # ------------------------------------------------------------------
    @api.model
    def exchange_credits_for_premium(self, user, months):
        """Debit 700 credits/month (max 3) and extend/activate premium.

        Returns the new premium end_date (datetime).
        """
        lang_en = (self.env.context.get("lang") or "").startswith("en")

        def err(pt, en):
            return UserError(en if lang_en else pt)

        months = int(months or 0)
        if months < 1 or months > PREMIUM_EXCHANGE_MAX_MONTHS:
            raise err("Escolhe entre 1 e %d meses."
                      % PREMIUM_EXCHANGE_MAX_MONTHS,
                      "Choose between 1 and %d months."
                      % PREMIUM_EXCHANGE_MAX_MONTHS)
        Subscription = self.env["user.subscription"].sudo()
        if Subscription.is_premium_for_all_enabled():
            raise err("O premium está ativo para todos neste momento; "
                      "não precisas de trocar créditos.",
                      "Premium is currently enabled for everyone; "
                      "no need to exchange credits.")

        cost = PREMIUM_EXCHANGE_CREDITS_PER_MONTH * months
        account = self.env["carddecks.ai.credit.account"].sudo() \
            .get_or_create(user)
        if account.balance < cost:
            raise err(
                "Créditos insuficientes (saldo %d, precisas de %d)."
                % (account.balance, cost),
                "Not enough credits (balance %d, needed %d)."
                % (account.balance, cost))

        now = fields.Datetime.now()
        with self.env.cr.savepoint():
            account.debit(cost, "premium_extension:%d" % months)
            subscription = Subscription.search([
                ("user_id", "=", user.id),
                ("state", "=", "active"),
                ("plan_id.plan_type", "=", "premium"),
            ], limit=1)
            if subscription:
                base = max(now, subscription.end_date or now)
                subscription.write({
                    "end_date": base + timedelta(days=30 * months),
                    "duration_months": (subscription.duration_months or 0)
                                       + months,
                    "last_activity_date": now,
                })
            else:
                plan = self.env["subscription.plan"].sudo().search([
                    ("plan_type", "=", "premium"),
                    ("is_active", "=", True),
                ], limit=1)
                if not plan:
                    raise err("Plano premium não encontrado. "
                              "Contacta o suporte.",
                              "Premium plan not found. "
                              "Please contact support.")
                subscription = Subscription.create_subscription(
                    user.id, plan.id, payment_success=True,
                    billing_period="monthly")
                subscription.write({
                    "end_date": now + timedelta(days=30 * months),
                    "duration_months": months,
                    "amount_paid": 0.0,
                    "actual_price": 0.0,
                    "payment_status": "paid",
                })
        return subscription.end_date


class DeckEntitlement(models.Model):
    _name = "carddecks_marketplace.entitlement"
    _description = "Deck Entitlement"
    _order = "create_date desc"

    deck_id = fields.Many2one("carddecks.deck", required=True, ondelete="cascade", index=True)
    user_id = fields.Many2one("res.users", required=True, ondelete="cascade", index=True)
    purchase_id = fields.Many2one("carddecks_marketplace.purchase", ondelete="set null")

    active = fields.Boolean(default=True, index=True)

    _sql_constraints = [
        ("entitlement_unique", "unique(deck_id, user_id)", "User already owns this deck."),
    ]
