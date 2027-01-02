# -*- coding: utf-8 -*-
"""Gift credits to other people by email.

The sender is debited immediately (credits held by the pending gift),
the recipient gets an email with a one-time claim link, and only an
account whose email matches the recipient email can claim. Unclaimed
gifts expire after GIFT_EXPIRY_DAYS and the credits go back to the
sender; the sender (or an admin) can also cancel a pending gift for
the same refund. Only the SHA-256 hash of the claim token is stored,
like the premium invites in subscription_plans.
"""
import hashlib
import logging
import secrets
from datetime import timedelta
from html import escape

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

GIFT_EXPIRY_DAYS = 30
MAX_GIFT_RECIPIENTS = 10
MAX_PENDING_GIFTS_PER_SENDER = 20
MAX_GIFT_MESSAGE_CHARS = 500


def hash_token(token):
    return hashlib.sha256((token or '').encode('utf-8')).hexdigest()


class CreditGift(models.Model):
    _name = 'carddecks_marketplace.credit.gift'
    _description = 'Credit Gift'
    _order = 'create_date desc'

    sender_user_id = fields.Many2one(
        'res.users', string='Sender', required=True, index=True,
        readonly=True)
    recipient_email = fields.Char(
        string='Recipient Email', required=True, index=True, readonly=True)
    amount = fields.Integer(string='Credits', required=True, readonly=True)
    message = fields.Text(string='Personal Message', readonly=True)
    lang = fields.Char(string='Email Language', default='pt_PT',
                       readonly=True)
    state = fields.Selection([
        ('pending', 'Pending'),
        ('claimed', 'Claimed'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
    ], string='State', default='pending', required=True, index=True,
        readonly=True)
    token_hash = fields.Char(
        string='Token Hash', required=True, index=True, readonly=True)
    expires_at = fields.Datetime(string='Expires At', required=True,
                                 readonly=True)
    claimed_by = fields.Many2one('res.users', string='Claimed By',
                                 readonly=True)
    claimed_at = fields.Datetime(string='Claimed At', readonly=True)
    refunded_at = fields.Datetime(string='Refunded At', readonly=True)

    _sql_constraints = [
        ('token_hash_unique', 'unique(token_hash)',
         'Gift token already exists.'),
        ('amount_positive', 'CHECK(amount > 0)',
         'Gift amount must be positive.'),
    ]

    # ------------------------------------------------------------------
    # Creation (debit sender + email recipients)
    # ------------------------------------------------------------------
    @api.model
    def create_gifts(self, sender, raw_emails, amount, message='',
                     is_en=False, base_url=''):
        """Debit sender and create one pending gift per recipient.

        raw_emails: iterable of raw strings. Returns list of
        (gift, clear_token). Raises UserError (PT/EN) on any problem,
        debiting nothing.
        """
        def err(pt, en):
            return UserError(en if is_en else pt)

        try:
            amount = int(amount)
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            raise err('Indica quantos créditos queres oferecer a cada '
                      'pessoa (pelo menos 1).',
                      'Enter how many credits to gift each person '
                      '(at least 1).')
        message = (message or '').strip()
        if len(message) > MAX_GIFT_MESSAGE_CHARS:
            raise err('A mensagem pessoal pode ter no máximo %d '
                      'caracteres.' % MAX_GIFT_MESSAGE_CHARS,
                      'The personal message can be at most %d '
                      'characters.' % MAX_GIFT_MESSAGE_CHARS)
        emails = []
        for raw in raw_emails or []:
            normalized = email_normalize((raw or '').strip())
            if not normalized:
                raise err('Email inválido: %s' % (raw or '').strip(),
                          'Invalid email: %s' % (raw or '').strip())
            if normalized not in emails:
                emails.append(normalized)
        if not emails:
            raise err('Indica pelo menos um email de destinatário.',
                      'Enter at least one recipient email.')
        if len(emails) > MAX_GIFT_RECIPIENTS:
            raise err('Podes oferecer a no máximo %d pessoas de cada '
                      'vez.' % MAX_GIFT_RECIPIENTS,
                      'You can gift at most %d people at a time.'
                      % MAX_GIFT_RECIPIENTS)
        sender_email = email_normalize(sender.email or '')
        if sender_email and sender_email in emails:
            raise err('Não podes oferecer créditos a ti próprio.',
                      'You cannot gift credits to yourself.')
        pending = self.sudo().search_count([
            ('sender_user_id', '=', sender.id), ('state', '=', 'pending')])
        if pending + len(emails) > MAX_PENDING_GIFTS_PER_SENDER:
            raise err('Tens %d ofertas pendentes (máximo %d). Espera que '
                      'sejam recebidas ou cancela alguma abaixo.'
                      % (pending, MAX_PENDING_GIFTS_PER_SENDER),
                      'You have %d pending gifts (maximum %d). Wait for '
                      'them to be claimed or cancel one below.'
                      % (pending, MAX_PENDING_GIFTS_PER_SENDER))

        total = amount * len(emails)
        account = self.env['carddecks.ai.credit.account'].sudo(
        ).get_or_create(sender)
        # Lock the account row so two concurrent gifts cannot both
        # pass the balance check and overdraw.
        self.env.cr.execute(
            'SELECT id FROM carddecks_ai_credit_account '
            'WHERE id = %s FOR UPDATE', (account.id,))
        account.invalidate_recordset(['balance'])
        if account.balance < total:
            raise err('Saldo insuficiente: tens %d créditos e a oferta '
                      'total é %d (%d × %d pessoas). Compra mais '
                      'créditos acima ou oferece menos.'
                      % (account.balance, total, amount, len(emails)),
                      'Not enough balance: you have %d credits and the '
                      'gift total is %d (%d × %d people). Buy more '
                      'credits above or gift less.'
                      % (account.balance, total, amount, len(emails)))

        expires_at = fields.Datetime.now() + timedelta(
            days=GIFT_EXPIRY_DAYS)
        result = []
        for email in emails:
            token = secrets.token_urlsafe(32)
            gift = self.sudo().create({
                'sender_user_id': sender.id,
                'recipient_email': email,
                'amount': amount,
                'message': message,
                'lang': 'en_US' if is_en else 'pt_PT',
                'token_hash': hash_token(token),
                'expires_at': expires_at,
            })
            result.append((gift, token))
        # One debit for the whole batch, after gifts exist so the
        # move reason can reference them.
        account.debit(total, 'Gift credits to %s (gift %s)' % (
            ', '.join(emails),
            ', '.join(str(g.id) for g, _t in result)))
        for gift, token in result:
            gift._send_recipient_email(token, base_url)
        return result

    def _claim_url(self, token, base_url=''):
        base = (base_url or '').rstrip('/')
        if not base:
            base = (self.env['ir.config_parameter'].sudo().get_param(
                'web.base.url', '') or '').rstrip('/')
        prefix = '/en' if (self.lang or '').startswith('en') else ''
        return '%s%s/credits/gift/%s' % (base, prefix, token)

    def _send_recipient_email(self, token, base_url=''):
        self.ensure_one()
        is_en = (self.lang or '').startswith('en')
        sender = self.sender_user_id
        sender_name = sender.name or sender.email or 'Relational Games'
        claim_url = self._claim_url(token, base_url)
        expiry = self.expires_at.strftime('%d/%m/%Y')
        personal = ''
        if self.message:
            personal = (
                '<blockquote style="border-left:3px solid #C65D6B;'
                'margin:1rem 0;padding:.2rem 1rem;color:#444">%s'
                '</blockquote>' % escape(self.message).replace(
                    '\n', '<br/>'))
        if is_en:
            subject = '%s gifted you %d credits on Relational Games' % (
                sender_name, self.amount)
            body = (
                '<p>Hello,</p>'
                '<p><strong>%s</strong> (%s) gifted you '
                '<strong>%d credits</strong> on Relational Games. '
                'Credits buy card decks in the marketplace, generate '
                'decks and images with AI, and can be exchanged for '
                'premium.</p>%s'
                '<p><strong>How to receive them:</strong></p>'
                '<ol><li>Open the link below.</li>'
                '<li>Sign in, or create a free account, '
                '<strong>with this email address</strong> (%s) — the '
                'credits can only be claimed by this email.</li>'
                '<li>Press "Claim my credits" and they land in your '
                'balance straight away.</li></ol>'
                '<p><a href="%s" style="display:inline-block;'
                'background:#075F63;color:#fff;padding:.7rem 1.4rem;'
                'border-radius:.5rem;text-decoration:none">'
                'Claim my %d credits</a></p>'
                '<p>The link is valid until %s. If it expires, the '
                'credits return to %s. If you were not expecting this, '
                'you can ignore this email.</p>'
                '<p>Relational Games</p>'
            ) % (escape(sender_name), escape(sender.email or ''),
                 self.amount, personal, escape(self.recipient_email),
                 escape(claim_url, quote=True), self.amount, expiry,
                 escape(sender_name))
        else:
            subject = '%s ofereceu-te %d créditos no Relational Games' % (
                sender_name, self.amount)
            body = (
                '<p>Olá,</p>'
                '<p><strong>%s</strong> (%s) ofereceu-te '
                '<strong>%d créditos</strong> no Relational Games. '
                'Os créditos compram baralhos no marketplace, geram '
                'baralhos e imagens com IA e podem ser trocados por '
                'premium.</p>%s'
                '<p><strong>Como recebê-los:</strong></p>'
                '<ol><li>Abre o link abaixo.</li>'
                '<li>Entra, ou cria uma conta gratuita, '
                '<strong>com este endereço de email</strong> (%s) — os '
                'créditos só podem ser recebidos por este email.</li>'
                '<li>Carrega em "Receber os meus créditos" e ficam '
                'logo no teu saldo.</li></ol>'
                '<p><a href="%s" style="display:inline-block;'
                'background:#075F63;color:#fff;padding:.7rem 1.4rem;'
                'border-radius:.5rem;text-decoration:none">'
                'Receber os meus %d créditos</a></p>'
                '<p>O link é válido até %s. Se expirar, os créditos '
                'voltam para %s. Se não estavas à espera disto, podes '
                'ignorar este email.</p>'
                '<p>Relational Games</p>'
            ) % (escape(sender_name), escape(sender.email or ''),
                 self.amount, personal, escape(self.recipient_email),
                 escape(claim_url, quote=True), self.amount, expiry,
                 escape(sender_name))
        try:
            mail = self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body,
                'email_to': self.recipient_email,
                'reply_to': sender.email or False,
            })
            mail.send()
        except Exception:
            # Gift stays pending and claimable; sender can cancel it
            # below for a refund if the email never arrives.
            _logger.exception(
                'Credit gift %s: recipient email failed', self.id)

    # ------------------------------------------------------------------
    # Claim / cancel / expire
    # ------------------------------------------------------------------
    @api.model
    def find_by_token(self, token):
        if not token:
            return self.browse()
        return self.sudo().search(
            [('token_hash', '=', hash_token(token))], limit=1)

    def _lock(self):
        self.ensure_one()
        self.env.cr.execute(
            'SELECT id FROM carddecks_marketplace_credit_gift '
            'WHERE id = %s FOR UPDATE', (self.id,))
        self.invalidate_recordset()

    def is_expired(self):
        self.ensure_one()
        return bool(self.expires_at
                    and self.expires_at < fields.Datetime.now())

    def claim(self, user):
        """Credit the recipient. Caller checked email match."""
        self.ensure_one()
        self._lock()
        if self.state != 'pending':
            return False
        if self.is_expired():
            self._refund('expired')
            return False
        account = self.env['carddecks.ai.credit.account'].sudo(
        ).get_or_create(user)
        account.credit(
            self.amount,
            'Gift credits from %s (gift %d)' % (
                self.sender_user_id.email or self.sender_user_id.name,
                self.id))
        self.write({
            'state': 'claimed',
            'claimed_by': user.id,
            'claimed_at': fields.Datetime.now(),
        })
        return True

    def _refund(self, new_state):
        self.ensure_one()
        account = self.env['carddecks.ai.credit.account'].sudo(
        ).get_or_create(self.sender_user_id)
        account.credit(
            self.amount,
            'Gift refund (%s) to %s (gift %d)' % (
                new_state, self.recipient_email, self.id))
        self.write({
            'state': new_state,
            'refunded_at': fields.Datetime.now(),
        })

    def cancel_and_refund(self):
        self.ensure_one()
        self._lock()
        if self.state != 'pending':
            return False
        self._refund('cancelled')
        return True

    def action_cancel_and_refund(self):
        """Backend button (admin)."""
        for gift in self:
            gift.sudo().cancel_and_refund()
        return True

    @api.model
    def _cron_expire_gifts(self):
        now = fields.Datetime.now()
        gifts = self.sudo().search([
            ('state', '=', 'pending'), ('expires_at', '<', now)])
        for gift in gifts:
            try:
                with self.env.cr.savepoint():
                    gift._lock()
                    if gift.state == 'pending' and gift.is_expired():
                        gift._refund('expired')
            except Exception:
                _logger.exception(
                    'Credit gift %s: expiry refund failed', gift.id)
