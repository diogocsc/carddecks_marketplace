# -*- coding: utf-8 -*-
"""Platform credits (marketplace-owned since 16.0.1.23.0).

Model names/tables intentionally keep the historical
carddecks.ai.credit.* names so balances and moves survive the move
from carddecks_ai without a data migration.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError


class CreditAccount(models.Model):
    _name = 'carddecks.ai.credit.account'
    _description = 'Credit account'

    user_id = fields.Many2one('res.users', required=True, index=True)
    balance = fields.Integer(default=0)
    monthly_allowance = fields.Integer(default=1000)
    last_allowance_date = fields.Date()

    _sql_constraints = [
        ('user_unique', 'unique(user_id)', 'One credit account per user.'),
    ]

    @api.model
    def get_or_create(self, user):
        account = self.sudo().search([('user_id', '=', user.id)], limit=1)
        if not account:
            account = self.sudo().create({'user_id': user.id})
        return account

    def debit(self, amount, reason):
        self.ensure_one()
        if amount <= 0:
            return
        if self.balance < amount:
            lang = self.env.context.get('lang') or ''
            if lang.startswith('en'):
                raise UserError(
                    'Not enough credits (balance %d, needed %d). '
                    'Buy more credits or wait for next month allowance.'
                    % (self.balance, amount))
            raise UserError(
                'Créditos insuficientes (saldo %d, precisas de %d). '
                'Compra mais créditos ou espera pela reposição mensal.'
                % (self.balance, amount))
        self.balance -= amount
        self.env['carddecks.ai.credit.move'].sudo().create({
            'account_id': self.id, 'amount': -amount, 'reason': reason,
        })

    def credit(self, amount, reason):
        self.ensure_one()
        if amount <= 0:
            return
        self.balance += amount
        self.env['carddecks.ai.credit.move'].sudo().create({
            'account_id': self.id, 'amount': amount, 'reason': reason,
        })


    @api.model
    def _cron_monthly_allowance(self):
        """Top premium users up to their monthly allowance (no rollover)."""
        today = fields.Date.context_today(self)
        for account in self.sudo().search([]):
            last = account.last_allowance_date
            if last and (last.year, last.month) == (today.year, today.month):
                continue
            plan = self.env['user.subscription'].sudo().get_effective_plan_type(
                account.user_id.id)
            if plan != 'premium':
                continue
            if account.balance < account.monthly_allowance:
                account.credit(account.monthly_allowance - account.balance,
                               'Monthly premium allowance')
            account.last_allowance_date = today


class ResUsersCredits(models.Model):
    _inherit = 'res.users'

    def marketplace_credit_balance(self):
        """Current credit balance (0 without account; never creates one,
        so it is safe to call from the site header on every page)."""
        self.ensure_one()
        if self._is_public():
            return 0
        account = self.env['carddecks.ai.credit.account'].sudo().search(
            [('user_id', '=', self.id)], limit=1)
        return account.balance if account else 0

    def marketplace_credit_balance_formatted(self, is_en=False):
        balance = self.marketplace_credit_balance()
        formatted = '{:,}'.format(balance)
        return formatted if is_en else formatted.replace(',', '.')


class CreditMove(models.Model):
    _name = 'carddecks.ai.credit.move'
    _description = 'Credit movement'
    _order = 'create_date desc'

    account_id = fields.Many2one('carddecks.ai.credit.account', required=True, index=True)
    amount = fields.Integer(required=True)
    reason = fields.Char()

