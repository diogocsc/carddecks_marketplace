# -*- coding: utf-8 -*-
"""Adopt credit records previously owned by carddecks_ai.

Credits moved ai -> marketplace in marketplace 16.0.1.23.0 /
carddecks_ai 16.0.1.44.0; carddecks_ai now depends on
carddecks_marketplace, so upgrading both in one command loads
marketplace first. Reassigning ir_model_data ownership here makes
this module's data load update the existing template/view/action/
menu/cron/rules/ACLs instead of duplicating them, and the later
carddecks_ai upgrade then has no credit records left to delete.
Model/table/column names (carddecks.ai.credit.*) are unchanged, so
balances and moves are preserved; model/field xmlids are re-homed
by the registry reflect to the module now defining the models.
Idempotent; fresh install is a no-op.
"""
import logging
_logger = logging.getLogger(__name__)
XMLIDS = (
    'credits_page', 'view_ai_credit_account_tree',
    'action_ai_credit_account', 'menu_ai_credit_account',
    'cron_monthly_allowance',
    'rule_ai_credit_account_own', 'rule_ai_credit_account_admin',
    'rule_ai_credit_move_own', 'rule_ai_credit_move_admin',
    'access_ai_credit_account_user', 'access_ai_credit_move_user',
    'access_ai_credit_account_admin', 'access_ai_credit_move_admin',
)
VIEW_XMLIDS = ('credits_page', 'view_ai_credit_account_tree')

def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE ir_model_data imd SET module='carddecks_marketplace',
               noupdate=FALSE
        WHERE imd.module='carddecks_ai' AND imd.name IN %s
          AND NOT EXISTS (SELECT 1 FROM ir_model_data other
                          WHERE other.module='carddecks_marketplace'
                            AND other.name=imd.name)
        RETURNING imd.name
    """, (XMLIDS,))
    moved = sorted(r[0] for r in cr.fetchall())
    if moved:
        _logger.info('carddecks_marketplace 16.0.1.23.0: adopted credit '
                     'record(s) from carddecks_ai: %s', ', '.join(moved))
    # Drop stale translated arch of adopted views (templates handle
    # PT/EN themselves); backup first, same pattern as other modules.
    cr.execute("""SELECT column_name FROM information_schema.columns
                  WHERE table_name='ir_ui_view' AND column_name='arch_db'""")
    if not cr.fetchone():
        return
    cr.execute("""
        SELECT imd.name, v.id, v.arch_db::text FROM ir_model_data imd
        JOIN ir_ui_view v ON v.id=imd.res_id
        WHERE imd.module='carddecks_marketplace' AND imd.model='ir.ui.view'
          AND imd.name IN %s AND jsonb_typeof(v.arch_db)='object'
          AND (SELECT count(*) FROM jsonb_object_keys(v.arch_db)) > 1
    """, (VIEW_XMLIDS,))
    rows = cr.fetchall()
    if not rows:
        return
    cr.execute("""CREATE TABLE IF NOT EXISTS carddecks_marketplace_view_arch_backup (
        id SERIAL PRIMARY KEY, module VARCHAR NOT NULL, xmlid VARCHAR NOT NULL,
        res_id INTEGER NOT NULL, migration_version VARCHAR NOT NULL,
        arch TEXT, backed_up_at TIMESTAMP NOT NULL DEFAULT NOW())""")
    for name, res_id, arch in rows:
        cr.execute("""INSERT INTO carddecks_marketplace_view_arch_backup
            (module, xmlid, res_id, migration_version, arch)
            SELECT %s,%s,%s,%s,%s WHERE NOT EXISTS (
              SELECT 1 FROM carddecks_marketplace_view_arch_backup b
              WHERE b.module=%s AND b.xmlid=%s AND b.res_id=%s
                AND b.migration_version=%s)""",
            ('carddecks_marketplace', name, res_id, '16.0.1.23.0', arch,
             'carddecks_marketplace', name, res_id, '16.0.1.23.0'))
    cr.execute("""
        UPDATE ir_ui_view v SET arch_db = CASE WHEN v.arch_db ? 'en_US'
            THEN jsonb_build_object('en_US', v.arch_db->'en_US')
            ELSE '{}'::jsonb END
        FROM ir_model_data imd WHERE imd.res_id=v.id
          AND imd.module='carddecks_marketplace' AND imd.model='ir.ui.view'
          AND imd.name IN %s AND jsonb_typeof(v.arch_db)='object'
          AND (SELECT count(*) FROM jsonb_object_keys(v.arch_db)) > 1
    """, (VIEW_XMLIDS,))
