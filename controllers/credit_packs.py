# -*- coding: utf-8 -*-
"""Credit packs: page, visitor signup and Stripe Checkout.

Moved from carddecks_ai in 16.0.1.23.0. Canonical routes are
/credits*; legacy /ai/credits* routes keep working (old Stripe
success URLs and bookmarks).
"""
import logging
import re
from urllib.parse import quote, urlparse

from odoo import http
from odoo.http import request
from odoo.exceptions import UserError
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

CREDIT_PACKS = {'500': (500, 499), '1500': (1500, 1199)}  # credits, cents EUR


def public_base_url(scheme, host, forwarded_proto=''):
    """Force https for Stripe return URLs behind nginx (see git history)."""
    host = (host or '').strip()
    hostname = host.split(':')[0].lower()
    if hostname in ('localhost', '127.0.0.1', '::1'):
        proto = (forwarded_proto or scheme or 'http').split(',')[0].strip()
        if proto not in ('http', 'https'):
            proto = 'http'
    else:
        proto = 'https'
    return '%s://%s' % (proto, host)


class CreditPacksController(http.Controller):
    @staticmethod
    def _safe_next(value):
        """Only local return paths; never an open redirect."""
        value = (value or '').strip()
        if not value.startswith('/') or value.startswith('//'):
            return ''
        parsed = urlparse(value)
        if parsed.scheme or parsed.netloc:
            return ''
        return value

    def _credits_context(self, pack='', next_url=''):
        pack = pack if pack in CREDIT_PACKS else ''
        next_url = self._safe_next(next_url)
        if not next_url:
            referer = request.httprequest.referrer or ''
            path = urlparse(referer).path or ''
            if path.startswith('/deck/') and path.endswith('/buy-credits'):
                next_url = path
        if pack:
            request.session['credits_pack'] = pack
        else:
            pack = request.session.get('credits_pack') or ''
            if pack not in CREDIT_PACKS:
                pack = ''
        if next_url:
            request.session['credits_next'] = next_url
        else:
            next_url = self._safe_next(request.session.get('credits_next'))
        return pack, next_url

    def _is_en(self):
        lang = getattr(request, 'lang', None)
        code = getattr(lang, 'code', None) \
            or (lang if isinstance(lang, str) else None) \
            or request.httprequest.cookies.get('frontend_lang') \
            or request.env.context.get('lang') or ''
        return isinstance(code, str) and code.startswith('en')

    def _render_credits_page(self, pack='', next_url='', message='',
                             error='', gift_form=None):
        pack, next_url = self._credits_context(pack, next_url)
        is_visitor = request.env.user._is_public()
        balance = 0
        gifts_sent = gifts_received = []
        if not is_visitor:
            account = request.env['carddecks.ai.credit.account'].get_or_create(
                request.env.user)
            balance = account.balance
            Gift = request.env['carddecks_marketplace.credit.gift'].sudo()
            gifts_sent = Gift.search(
                [('sender_user_id', '=', request.env.user.id)], limit=20)
            gifts_received = Gift.search(
                [('claimed_by', '=', request.env.user.id)], limit=20)
        redirect_url = '/credits'
        params = []
        if pack:
            params.append('pack=' + quote(pack))
        if next_url:
            params.append('next=' + quote(next_url, safe='/'))
        if params:
            redirect_url += '?' + '&'.join(params)
        response = request.render('carddecks_marketplace.credits_page', {
            'balance': balance, 'message': message, 'error': error,
            'is_visitor': is_visitor, 'selected_pack': pack,
            'next_url': next_url, 'redirect_url': redirect_url,
            'gifts_sent': gifts_sent, 'gifts_received': gifts_received,
            'gift_form': gift_form or {},
            'recaptcha_site_key': request.env['ir.config_parameter'].sudo().get_param('subscription_plans.recaptcha_v2_site_key') or '',
        })
        response.render()
        return response

    @http.route(['/credits', '/ai/credits'], type='http', auth='public', website=True)
    def credits_page(self, **kwargs):
        return self._render_credits_page(
            kwargs.get('pack', ''), kwargs.get('next', ''),
            message=kwargs.get('gift_msg', ''),
            error=kwargs.get('gift_error', ''))

    # ------------------------------------------------------------------
    # Gift credits by email
    # ------------------------------------------------------------------
    @http.route('/credits/gift', type='http', auth='user', website=True,
                methods=['POST'], csrf=True)
    def gift_credits(self, **post):
        is_en = self._is_en()
        raw = post.get('recipient_emails') or ''
        emails = [e for e in re.split(r'[,;\s]+', raw.strip()) if e]
        gift_form = {
            'recipient_emails': raw,
            'amount': post.get('amount') or '',
            'message': post.get('message') or '',
        }
        base = public_base_url(
            request.httprequest.scheme, request.httprequest.host,
            request.httprequest.headers.get('X-Forwarded-Proto', ''))
        try:
            with request.env.cr.savepoint():
                result = request.env[
                    'carddecks_marketplace.credit.gift'].create_gifts(
                        request.env.user, emails, post.get('amount'),
                        message=post.get('message') or '',
                        is_en=is_en, base_url=base)
        except UserError as e:
            return self._render_credits_page(
                error=str(e), gift_form=gift_form)
        except Exception:
            _logger.exception('Gift credits failed for user %s',
                              request.env.user.id)
            return self._render_credits_page(
                error=('Something went wrong sending the gift. '
                       'No credits were taken; please try again.'
                       if is_en else
                       'Algo correu mal ao enviar a oferta. '
                       'Nenhum crédito foi retirado; tenta outra vez.'),
                gift_form=gift_form)
        amount = result[0][0].amount
        if is_en:
            message = ('Gift sent: %d credits to each of %s. They get '
                       'an email explaining how to claim; unclaimed '
                       'gifts return to you after 30 days.' % (
                           amount,
                           ', '.join(g.recipient_email
                                     for g, _t in result)))
        else:
            message = ('Oferta enviada: %d créditos para cada um de '
                       '%s. Recebem um email a explicar como receber; '
                       'ofertas não recebidas voltam para ti ao fim '
                       'de 30 dias.' % (
                           amount,
                           ', '.join(g.recipient_email
                                     for g, _t in result)))
        return self._render_credits_page(message=message)

    @http.route('/credits/gift/<int:gift_id>/cancel', type='http',
                auth='user', website=True, methods=['POST'], csrf=True)
    def gift_cancel(self, gift_id, **post):
        is_en = self._is_en()
        gift = request.env['carddecks_marketplace.credit.gift'].sudo(
        ).browse(gift_id)
        if not gift.exists() or \
                gift.sender_user_id.id != request.env.user.id:
            return request.redirect('/credits#gift-credits')
        with request.env.cr.savepoint():
            cancelled = gift.cancel_and_refund()
        if cancelled:
            message = ('Gift cancelled: %d credits returned to your '
                       'balance.' % gift.amount if is_en else
                       'Oferta cancelada: %d créditos voltaram ao teu '
                       'saldo.' % gift.amount)
            return self._render_credits_page(message=message)
        return self._render_credits_page(error=(
            'That gift can no longer be cancelled.' if is_en else
            'Essa oferta já não pode ser cancelada.'))

    @http.route('/credits/gift/<string:token>', type='http',
                auth='public', website=True)
    def gift_claim_page(self, token, **kwargs):
        return self._render_gift_claim(token)

    @http.route('/credits/gift/<string:token>/claim', type='http',
                auth='user', website=True, methods=['POST'], csrf=True)
    def gift_claim(self, token, **post):
        gift = request.env['carddecks_marketplace.credit.gift'].sudo(
        ).find_by_token(token)
        user = request.env.user
        if gift and gift.state == 'pending' and \
                email_normalize(user.email or '') == gift.recipient_email:
            with request.env.cr.savepoint():
                gift.claim(user)
        return self._render_gift_claim(token)

    def _render_gift_claim(self, token, error=''):
        is_en = self._is_en()
        gift = request.env['carddecks_marketplace.credit.gift'].sudo(
        ).find_by_token(token)
        user = request.env.user
        is_visitor = user._is_public()
        email_matches = bool(
            gift and not is_visitor
            and email_normalize(user.email or '') == gift.recipient_email)
        balance = None
        if gift and gift.state == 'claimed' and email_matches:
            balance = user.marketplace_credit_balance()
        response = request.render(
            'carddecks_marketplace.gift_claim_page', {
                'gift': gift,
                'token': token,
                'is_en': is_en,
                'is_visitor': is_visitor,
                'email_matches': email_matches,
                'user_email': '' if is_visitor else (user.email or ''),
                'balance': balance,
                'error': error,
                'redirect_url': '/credits/gift/' + quote(token, safe=''),
                'recaptcha_site_key': request.env['ir.config_parameter'].sudo().get_param('subscription_plans.recaptcha_v2_site_key') or '',
            })
        response.render()
        return response

    @http.route(['/credits/buy/<string:pack>', '/ai/credits/buy/<string:pack>'], type='http', auth='public',
                website=True, methods=['POST'], csrf=True)
    def buy_credits(self, pack, **kwargs):
        import stripe
        pack, next_url = self._credits_context(pack, kwargs.get('next', ''))
        if not pack:
            return request.redirect('/credits')
        if request.env.user._is_public():
            target = '/credits?pack=' + quote(pack)
            if next_url:
                target += '&next=' + quote(next_url, safe='/')
            return request.redirect(target)
        credits, cents = CREDIT_PACKS[pack]
        config = request.env['stripe.payment'].sudo().get_stripe_config()
        stripe.api_key = config['secret_key']
        base = public_base_url(
            request.httprequest.scheme, request.httprequest.host,
            request.httprequest.headers.get('X-Forwarded-Proto', ''))
        # Dynamic payment methods: deliberately NO payment_method_types.
        # Stripe then shows whatever is enabled in the Dashboard
        # (Settings -> Payments -> Payment methods) and eligible for
        # EUR/PT: card (+ Apple Pay/Google Pay/Link wallets), MB WAY
        # and PayPal confirm instantly, which is what credit packs
        # need. Delayed-notification methods are excluded per session:
        # Multibanco (voucher paid hours/days later), SEPA Direct
        # Debit and bank transfer (customer_balance) complete the
        # Checkout Session while payment_status is still 'unpaid' and
        # only settle via checkout.session.async_payment_succeeded
        # webhooks -- which this module does not handle, so credits
        # would never land unless the buyer reopened the success URL.
        # If async methods are ever wanted, add the webhook first,
        # then drop them from this exclusion list.
        params = dict(
            mode='payment',
            line_items=[{
                'price_data': {
                    'currency': 'eur', 'unit_amount': cents,
                    'product_data': {'name': '%d credits' % credits},
                },
                'quantity': 1,
            }],
            excluded_payment_method_types=[
                'multibanco', 'sepa_debit', 'customer_balance'],
            # NOT session_id: that name is reserved by Odoo for its
            # own web session and is stripped from controller params,
            # so the Stripe reference never reached credits_success.
            success_url=base + '/credits/success?checkout_session_id={CHECKOUT_SESSION_ID}' + (('&next=' + quote(next_url, safe='/')) if next_url else ''),
            cancel_url=base + '/credits?pack=' + pack + (('&next=' + quote(next_url, safe='/')) if next_url else ''),
            client_reference_id=str(request.env.user.id),
            metadata={'credits': str(credits),
                      'user_id': str(request.env.user.id)},
        )
        try:
            session = stripe.checkout.Session.create(**params)
        except stripe.error.InvalidRequestError as exc:
            # Older Stripe API versions reject
            # excluded_payment_method_types; buying credits must not
            # break over it. The success route still only credits on
            # payment_status == 'paid', so retrying without the
            # exclusion is safe (async methods just stay pending).
            if 'excluded_payment_method_types' not in str(exc):
                raise
            _logger.warning(
                'Stripe API rejected excluded_payment_method_types; '
                'retrying credit-pack checkout without it')
            params.pop('excluded_payment_method_types')
            session = stripe.checkout.Session.create(**params)
        if not request.env['stripe.payment'].sudo(
        ).stripe_livemode_matches(session, config):
            _logger.error(
                'Stripe credit-pack Checkout Session mode mismatch; '
                'refusing redirect')
            return request.redirect('/credits')
        return request.redirect(session.url, code=303, local=False)

    @http.route(['/credits/success', '/ai/credits/success'], type='http', auth='public',
                website=False)
    def credits_success(self, checkout_session_id='', session_id='',
                        **kwargs):
        """Stripe return page: must NEVER 500.

        The buyer lands here straight from Stripe; a bare 500 looks
        like a lost payment. Any unexpected error is logged with its
        traceback and answered with a friendly page telling the buyer
        to reopen the URL (crediting is idempotent, so reopening is
        always safe).
        """
        try:
            return self._credits_success(
                checkout_session_id=checkout_session_id,
                session_id=session_id, **kwargs)
        except Exception:
            _logger.exception('Stripe credits success: unexpected error')
            try:
                request.env.cr.rollback()
            except Exception:
                pass
            try:
                is_en = ((request.httprequest.cookies.get('frontend_lang')
                          or request.httprequest.headers.get(
                              'Accept-Language') or '').startswith('en'))
            except Exception:
                is_en = False
            message = (
                'Something went wrong confirming your payment. '
                'Reopen this page in a moment; if you were charged, '
                'your credits will be added.' if is_en else
                'Algo correu mal a confirmar o pagamento. Reabre esta '
                'página daqui a pouco; se foste cobrado, os créditos '
                'serão adicionados.')
            html = (
                '<!DOCTYPE html><html lang="%s"><head>'
                '<meta charset="utf-8"><title>%s</title></head>'
                '<body style="font-family:sans-serif;background:#FAF2E4;'
                'color:#075F63;text-align:center;padding:3rem 1rem">'
                '<h1>%s</h1><p>%s</p>'
                '<p><a href="/credits">%s</a></p></body></html>'
                % ('en' if is_en else 'pt',
                   'Credits' if is_en else 'Créditos',
                   'Credits' if is_en else 'Créditos',
                   message,
                   'See my credits' if is_en else 'Ver os meus créditos'))
            return http.Response(
                html, content_type='text/html; charset=utf-8',
                headers={'Cache-Control': 'no-store'})

    def _credits_success(self, checkout_session_id='', session_id='',
                         **kwargs):
        """Stripe return page: direct 200, never a redirect.

        Deliberately auth='public' + website=False. With auth='user' +
        website=True the only redirects in this flow happen *before*
        this controller runs (login bounce / website lang-or-domain
        canonicalisation), and when the session cookie does not
        follow the buyer back from Stripe (http return URL, cookie
        host/secure mismatch behind the proxy) those layers bounce
        login <-> success until the browser reports "page isn't
        redirecting correctly" -- and the credits never land.

        The payer is taken from the Stripe session metadata (set by
        buy_credits from the logged-in user), not from the browser
        session, so crediting works even with no session at all.
        The unguessable session_id plus paid/amount/pack validation
        and idempotent crediting make this safe to expose.
        """
        import stripe
        from html import escape
        from urllib.parse import parse_qs
        # Resolve the Stripe reference from every source. The old
        # success_url used ?session_id=..., but session_id is Odoo's
        # own web-session parameter name: it is consumed/stripped
        # before controller kwargs are built, so credits_success
        # always saw '' and showed "No payment reference found"
        # (both for the Stripe redirect and for reopening the URL).
        # httprequest.args / the raw query string still carry it.
        # New purchases use checkout_session_id; old URLs keep
        # working via the raw-query fallback below.
        query = parse_qs(
            request.httprequest.query_string.decode(
                'utf-8', 'replace')
            if isinstance(request.httprequest.query_string, bytes)
            else (request.httprequest.query_string or ''))
        candidates = [
            checkout_session_id, session_id,
            kwargs.get('checkout_session_id'), kwargs.get('session_id'),
            (getattr(request, 'params', None) or {}).get('checkout_session_id'),
            (getattr(request, 'params', None) or {}).get('session_id'),
            request.httprequest.args.get('checkout_session_id'),
            request.httprequest.args.get('session_id'),
            request.httprequest.form.get('checkout_session_id'),
            request.httprequest.form.get('session_id'),
            (query.get('checkout_session_id') or [''])[0],
            (query.get('session_id') or [''])[0],
        ]
        session_id = next(
            (str(c).strip() for c in candidates
             if c and str(c).strip()), '')
        if not session_id:
            # Log parameter names only, never values/secrets.
            _logger.warning(
                'Stripe credits success: no checkout reference; '
                'path=%s query_keys=%s kwargs_keys=%s params_keys=%s',
                request.httprequest.path,
                sorted(query.keys()), sorted(kwargs.keys()),
                sorted((getattr(request, 'params', None) or {}).keys()))
        is_en = ((request.httprequest.cookies.get('frontend_lang')
                  or request.httprequest.headers.get('Accept-Language')
                  or '').startswith('en'))
        message = (
            'No payment reference found.' if is_en
            else 'Sem referência de pagamento.')
        balance = None
        next_url = self._safe_next(kwargs.get('next') or request.httprequest.args.get('next') or (query.get('next') or [''])[0])
        if session_id:
            try:
                config = request.env['stripe.payment'].sudo(
                ).get_stripe_config()
                stripe.api_key = config['secret_key']
                session = stripe.checkout.Session.retrieve(session_id)
                # Stripe objects are not dicts and have no .get();
                # normalize so the validation below can use .get().
                if hasattr(session, 'to_dict'):
                    session = session.to_dict()
            except Exception:
                _logger.exception('Stripe credits success: retrieve failed')
                session = None
                message = (
                    'Could not confirm the payment yet. '
                    'Reopen this page in a moment.'
                    if is_en else
                    'Ainda não foi possível confirmar o pagamento. '
                    'Reabre esta página daqui a pouco.')
            if session is not None:
                # Defense in depth: never credit a test session in a
                # live-configured database, or a live session in a
                # test-configured one. (Retrieval with the configured
                # secret key normally already enforces this.)
                mode_matches = request.env['stripe.payment'].sudo(
                ).stripe_livemode_matches(session, config)
                if not mode_matches:
                    _logger.error(
                        'Stripe credits success: livemode mismatch; '
                        'refusing to credit')
                meta = session.get('metadata') or {}
                try:
                    credits = int(meta.get('credits') or 0)
                    payer_id = int(meta.get('user_id') or 0)
                except (TypeError, ValueError):
                    credits, payer_id = 0, 0
                pack = CREDIT_PACKS.get(str(credits))
                payer = request.env['res.users'].sudo().browse(payer_id)
                valid = (
                    mode_matches
                    and session.get('payment_status') == 'paid'
                    and payer.exists()
                    and pack is not None and pack[0] == credits
                    and session.get('amount_total') == pack[1]
                    and (session.get('currency') or 'eur') == 'eur')
                if valid:
                    # Idempotent crediting: reopening this URL must
                    # credit once, never twice. The advisory lock
                    # also covers two concurrent opens.
                    reason = 'Stripe pack %s' % session_id
                    # Explicit sudo everywhere: this route is public,
                    # so the env user may be the public user with no
                    # ACL on credit accounts/moves. Savepoint so a
                    # failure mid-credit rolls back cleanly instead
                    # of leaving a half-written balance/move pair.
                    with request.env.cr.savepoint():
                        request.env.cr.execute(
                            'SELECT pg_advisory_xact_lock(hashtext(%s))',
                            (reason,))
                        Move = request.env[
                            'carddecks.ai.credit.move'].sudo()
                        account = request.env[
                            'carddecks.ai.credit.account'].sudo(
                            ).get_or_create(payer)
                        if Move.search_count([('reason', '=', reason)]):
                            message = (
                                '+%d credits already added. Thank you!'
                                % credits if is_en else
                                '+%d créditos já adicionados. Obrigado!'
                                % credits)
                        else:
                            account.sudo().credit(credits, reason)
                            message = (
                                '+%d credits added. Thank you!' % credits
                                if is_en else
                                '+%d créditos adicionados. Obrigado!'
                                % credits)
                        # Only show the balance to the payer's session.
                        if request.env.user.id == payer.id:
                            balance = account.sudo().balance
                elif session.get('payment_status') != 'paid':
                    # Never credit before 'paid'. A completed session
                    # that is still unpaid means a delayed method
                    # (e.g. Multibanco voucher) awaiting settlement;
                    # those are excluded at checkout creation, but if
                    # one ever gets through, reopening this page after
                    # paying credits it (idempotently).
                    if session.get('status') == 'complete':
                        message = (
                            'Payment pending confirmation; credits '
                            'are added once it confirms. Reopen this '
                            'page after paying.'
                            if is_en else
                            'Pagamento pendente de confirmação; os '
                            'créditos são adicionados quando '
                            'confirmar. Reabre esta página depois '
                            'de pagar.')
                    else:
                        message = (
                            'Payment not completed yet; '
                            'no credits added.'
                            if is_en else
                            'Pagamento ainda não concluído; '
                            'nenhum crédito adicionado.')
                else:
                    _logger.warning(
                        'Stripe credits success: session %s did not '
                        'validate (payer %s)', session_id, payer_id)
                    message = (
                        'Could not validate this payment. '
                        'Contact us if you were charged.'
                        if is_en else
                        'Não foi possível validar este pagamento. '
                        'Contacta-nos se foste cobrado.')
        balance_html = ''
        if balance is not None:
            balance_html = '<p>%s: <strong>%d</strong></p>' % (
                'Balance' if is_en else 'Saldo', balance)
        next_html = ''
        if next_url:
            next_html = ('<p><a href="%s" style="display:inline-block;'
                         'background:#C65D6B;color:#fff;padding:.7rem 1.4rem;'
                         'border-radius:.5rem;text-decoration:none">%s</a></p>'
                         % (escape(next_url, quote=True),
                            'Back to the deck purchase' if is_en else
                            'Voltar à compra do baralho'))
        html = (
            '<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, '
            'initial-scale=1"><title>%s</title></head>'
            '<body style="font-family:sans-serif;background:#FAF2E4;'
            'color:#075F63;text-align:center;padding:3rem 1rem">'
            '<h1>%s</h1><p>%s</p>%s%s'
            '<p><a href="/credits" style="display:inline-block;'
            'background:#075F63;color:#fff;padding:.7rem 1.4rem;'
            'border-radius:.5rem;text-decoration:none">%s</a></p>'
            '</body></html>'
            % ('en' if is_en else 'pt',
               'Credits' if is_en else 'Créditos',
               'Credits' if is_en else 'Créditos',
               escape(message), balance_html, next_html,
               'See my credits' if is_en else 'Ver os meus créditos'))
        return http.Response(
            html, content_type='text/html; charset=utf-8',
            headers={'Cache-Control': 'no-store'})

