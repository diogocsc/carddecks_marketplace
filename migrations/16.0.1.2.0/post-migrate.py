# -*- coding: utf-8 -*-
"""Force marketplace record rules into the right shape.

security/rules.xml was wrapped in <data noupdate="1">, so rule changes
(including the admin bypass rules added later) could be skipped on
upgrade for records already in the DB. The noupdate wrapper is removed
in 16.0.1.2.0; this migration additionally rewrites own/admin rules per
model, deactivates any other active global rule on these models (a
global rule is AND-ed and caps the admin bypass), and ensures the
admin ACL lines exist. Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

RULES = {
    'carddecks_marketplace.purchase': (
        'rule_marketplace_purchase_own', 'rule_marketplace_purchase_admin',
        "[('buyer_user_id', '=', user.id)]"),
    'carddecks_marketplace.seller': (
        'rule_marketplace_seller_own', 'rule_marketplace_seller_admin',
        "[('user_id', '=', user.id)]"),
    'carddecks_marketplace.entitlement': (
        'rule_marketplace_entitlement_own',
        'rule_marketplace_entitlement_admin',
        "[('user_id', '=', user.id)]"),
}


def _ensure_rule(env, xmlid, model, domain, groups):
    rule = env.ref('carddecks_marketplace.' + xmlid,
                   raise_if_not_found=False)
    vals = {
        'name': '%s: %s' % (model.model, xmlid),
        'model_id': model.id,
        'domain_force': domain,
        'groups': [(6, 0, groups.ids)],
        'perm_read': True, 'perm_write': True,
        'perm_create': True, 'perm_unlink': True,
        'active': True,
    }
    if rule:
        rule.write(vals)
    else:
        rule = env['ir.rule'].create(vals)
        env['ir.model.data'].create({
            'module': 'carddecks_marketplace', 'name': xmlid,
            'model': 'ir.rule', 'res_id': rule.id, 'noupdate': False,
        })
    _logger.info('Marketplace rules migration: ensured %s', xmlid)
    return rule


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    group_user = env.ref('base.group_user')
    group_portal = env.ref('base.group_portal')
    group_system = env.ref('base.group_system')
    for model_name, (own_xmlid, admin_xmlid, own_domain) in RULES.items():
        model = env['ir.model'].search(
            [('model', '=', model_name)], limit=1)
        if not model:
            _logger.warning('Marketplace rules migration: model %s '
                            'missing', model_name)
            continue
        own = _ensure_rule(env, own_xmlid, model, own_domain,
                           group_user + group_portal)
        admin = _ensure_rule(env, admin_xmlid, model, "[(1, '=', 1)]",
                             group_system)
        stray = env['ir.rule'].search([
            ('model_id', '=', model.id), ('groups', '=', False),
            ('active', '=', True), ('id', 'not in', (own.id, admin.id)),
        ])
        for rule in stray:
            _logger.warning(
                'Marketplace rules migration: deactivating global rule '
                '%s (%s) on %s', rule.id, rule.name, model_name)
            rule.write({'active': False})
        access = env['ir.model.access'].search(
            [('model_id', '=', model.id),
             ('group_id', '=', group_system.id)], limit=1)
        vals = {'name': '%s admin' % model_name, 'model_id': model.id,
                'group_id': group_system.id, 'perm_read': True,
                'perm_write': True, 'perm_create': True,
                'perm_unlink': True}
        if access:
            access.write(vals)
        else:
            env['ir.model.access'].create(vals)
    env['ir.rule'].clear_caches()
    _logger.info('Marketplace rules migration done')
