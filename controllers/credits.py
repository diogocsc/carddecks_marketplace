# -*- coding: utf-8 -*-
"""Phase 1 marketplace: decks for credits + premium exchange."""

import logging
from urllib.parse import quote

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

PRICE_TIERS = ("50", "100", "200", "300", "500")


class MarketplaceCreditsController(http.Controller):

    def _is_en(self):
        # request.lang is a res.lang record, not a string: use .code.
        lang = getattr(request, "lang", None)
        code = getattr(lang, "code", None) \
            or (lang if isinstance(lang, str) else None) \
            or request.httprequest.cookies.get("frontend_lang") \
            or request.env.context.get("lang") or ""
        return isinstance(code, str) and code.startswith("en")

    def _balance(self, user):
        try:
            account = request.env["carddecks.ai.credit.account"].sudo() \
                .get_or_create(user)
            return int(account.balance or 0)
        except Exception:
            _logger.exception("Could not read credit balance for user %s",
                              user.id)
            return 0

    def _render(self, template, values):
        # request.render() is lazy in Odoo: QWeb errors only surface
        # when the response is flattened, AFTER the controller returns,
        # so a plain try/except around request.render() cannot catch
        # them and the user gets a bare 500. Force rendering here.
        response = request.render(template, values)
        response.render()
        return response

    def _plan_type(self, user):
        try:
            return request.env["user.subscription"].sudo() \
                .get_effective_plan_type(user.id) or "free"
        except Exception:
            _logger.exception("Could not read plan for user %s", user.id)
            return "free"

    def _friendly_error(self, deck_id, message=None):
        is_en = self._is_en()
        text = message or (
            "This deck cannot be bought right now. "
            "Please go back and try again later."
            if is_en else
            "Este baralho não pode ser comprado neste momento. "
            "Volta atrás e tenta outra vez mais tarde.")
        try:
            return self._render(
                "carddecks_marketplace.buy_credits_error_page", {
                    "deck_id": deck_id, "is_en": is_en, "error": text})
        except Exception:
            _logger.exception("Buy-credits error page failed")
            return request.make_response(
                text, headers=[("Content-Type", "text/plain; charset=utf-8")])

    # ------------------------------------------------------------------
    # Buy with credits: confirmation page + confirm
    # ------------------------------------------------------------------
    @http.route("/deck/<int:deck_id>/buy-credits", type="http",
                auth="public", website=True)
    def buy_credits_page(self, deck_id, **kwargs):
        # Whole flow guarded: a free user with no credit account /
        # subscription must get the friendly page, never a 500.
        try:
            deck = request.env["carddecks.deck"].sudo().browse(deck_id)
            if not deck.exists() or not deck.marketplace_credits_available:
                return request.redirect("/deck/%d" % deck_id)
            user = request.env.user
            if user._is_public():
                return request.redirect(
                    "/web/login?redirect=/deck/%d/buy-credits" % deck_id)
            if deck.creator_user_id.id == user.id or \
                    user.has_group("base.group_system") or \
                    deck.marketplace_user_owns(user):
                return request.redirect("/deck/%d/play" % deck_id)
            return self._render_buy_page(deck)
        except Exception:
            _logger.exception(
                "Buy-credits page failed for deck %s user %s",
                deck_id, request.env.user.id)
            return self._friendly_error(deck_id)

    def _render_buy_page(self, deck, error=""):
        user = request.env.user
        price = deck.marketplace_credits_price()
        balance = self._balance(user)
        split = request.env["carddecks_marketplace.purchase"].sudo() \
            .credits_split(price)
        return self._render("carddecks_marketplace.buy_credits_page", {
            "deck": deck,
            "user": user,
            "price": price,
            "commission_percent": split["commission_percent"],
            "seller_percent": split["seller_percent"],
            "commission_credits": split["commission_credits"],
            "seller_credits": split["seller_credits"],
            "balance": balance,
            "balance_after": balance - price,
            "missing": max(price - balance, 0),
            "sellable": bool(price > 0 and deck.creator_user_id
                             and deck.marketplace_credits_sellable()),
            "not_sellable_reason": (
                "missing_seller" if not deck.creator_user_id else
                "invalid_price" if price <= 0 else
                "seller_not_premium"
                if not deck.marketplace_seller_is_premium() else
                "not_listed"
                if not deck.marketplace_credits_available else ""),
            "is_premium": self._plan_type(user) == "premium",
            "error": error,
            "is_en": self._is_en(),
        })

    @http.route("/deck/<int:deck_id>/buy-credits/confirm", type="http",
                auth="user", website=True, methods=["POST"], csrf=True)
    def buy_credits_confirm(self, deck_id, **kwargs):
        deck = request.env["carddecks.deck"].sudo().browse(deck_id)
        if not deck.exists():
            return request.not_found()
        try:
            with request.env.cr.savepoint():
                request.env["carddecks_marketplace.purchase"] \
                    .buy_with_credits(deck, request.env.user)
        except UserError as e:
            try:
                return self._render_buy_page(deck, error=str(e))
            except Exception:
                _logger.exception(
                    "Buy-credits error page failed for deck %s", deck_id)
                return self._friendly_error(deck_id, str(e))
        except Exception:
            _logger.exception(
                "Buy-credits confirm failed for deck %s user %s",
                deck_id, request.env.user.id)
            return self._friendly_error(deck_id)
        return request.redirect("/deck/%d/play?bought=1" % deck_id)

    # ------------------------------------------------------------------
    # Sell: put deck on sale for credits (premium creators only)
    # ------------------------------------------------------------------
    @http.route("/marketplace/deck/<int:deck_id>/sell", type="http",
                auth="user", website=True, methods=["POST"], csrf=True)
    def sell_deck_credits(self, deck_id, **post):
        user = request.env.user
        deck = request.env["carddecks.deck"].sudo().browse(deck_id)
        if not deck.exists() or (deck.creator_user_id.id != user.id
                and not user.has_group("base.group_system")):
            return request.redirect("/my/decks")
        is_en = self._is_en()

        def back(msg, is_error=False):
            param = "marketplace_error" if is_error else "marketplace_msg"
            return request.redirect("/my/deck/%d/edit?%s=%s"
                                    % (deck_id, param, quote(msg)))

        for_sale = bool(post.get("for_sale_credits"))
        if not for_sale:
            deck.write({"marketplace_for_sale_credits": False})
            return back("Deck removed from sale." if is_en
                        else "Baralho retirado da venda.")

        plan = request.env["user.subscription"].sudo() \
            .get_effective_plan_type(user.id)
        if plan != "premium" and not user.has_group("base.group_system"):
            return back("Only premium users can sell decks." if is_en
                        else "Só utilizadores premium podem vender baralhos.",
                        is_error=True)
        if not deck.is_public or deck.approval_status != "approved":
            return back("The deck must be public and approved to be sold."
                        if is_en else
                        "O baralho tem de estar público e aprovado "
                        "para ser vendido.", is_error=True)
        price = post.get("price_credits") or ""
        if price not in PRICE_TIERS:
            return back("Choose a price tier." if is_en
                        else "Escolhe um escalão de preço.", is_error=True)
        deck.write({
            "marketplace_for_sale_credits": True,
            "marketplace_price_credits": price,
            "marketplace_active": True,
        })
        return back("Deck on sale for %s credits." % price if is_en
                    else "Baralho à venda por %s créditos." % price)

    # ------------------------------------------------------------------
    # Purchased decks
    # ------------------------------------------------------------------
    @http.route("/my/purchased", type="http", auth="user", website=True)
    def my_purchased(self, **kwargs):
        user = request.env.user
        entitlements = request.env["carddecks_marketplace.entitlement"] \
            .sudo().search([("user_id", "=", user.id),
                            ("active", "=", True)])
        return request.render("carddecks_marketplace.purchased_page", {
            "entitlements": entitlements,
            "user": user,
            "is_en": self._is_en(),
        })

    # ------------------------------------------------------------------
    # Exchange credits for premium months
    # ------------------------------------------------------------------
    @http.route("/marketplace/premium/exchange", type="http",
                auth="user", website=True, methods=["GET", "POST"],
                csrf=True)
    def premium_exchange(self, **post):
        user = request.env.user
        is_en = self._is_en()
        message = ""
        error = ""
        if request.httprequest.method == "POST":
            try:
                end_date = request.env["carddecks_marketplace.purchase"] \
                    .exchange_credits_for_premium(
                        user, post.get("months") or 1)
                message = ("Premium active until %s."
                           % end_date.strftime("%d/%m/%Y")) if is_en else \
                          ("Premium ativo até %s."
                           % end_date.strftime("%d/%m/%Y"))
            except UserError as e:
                error = str(e)
        subscription = request.env["user.subscription"].sudo().search([
            ("user_id", "=", user.id),
            ("state", "=", "active"),
            ("plan_id.plan_type", "=", "premium"),
        ], limit=1)
        return request.render(
            "carddecks_marketplace.premium_exchange_page", {
                "user": user,
                "balance": self._balance(user),
                "premium_end": subscription.end_date if subscription
                               else False,
                "message": message,
                "error": error,
                "is_en": is_en,
            })
