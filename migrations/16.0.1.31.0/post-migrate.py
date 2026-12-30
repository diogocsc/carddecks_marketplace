# -*- coding: utf-8 -*-
import logging
_logger = logging.getLogger(__name__)

def _backfill(cr, version):
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    Deck = env["carddecks.deck"].sudo()
    if "listing_status" not in Deck._fields:
        return
    decks = Deck.search([
        ("listing_status", "=", "for_sale"),
        ("marketplace_for_sale_credits", "=", False),
        ("marketplace_price_credits", "!=", False),
    ])
    if decks:
        decks.write({"marketplace_for_sale_credits": True})
        _logger.info("Activated credits sale for %s listing-only deck(s)", len(decks))
    # Refresh stored availability after any legacy sale-state drift.
    sale = Deck.search(["|", "|",
        ("listing_status", "=", "for_sale"),
        ("marketplace_for_sale_credits", "=", True),
        ("marketplace_for_sale", "=", True)])
    if sale:
        sale._compute_marketplace_credits_available()
        sale._compute_marketplace_is_available()


_logger = logging.getLogger(__name__)
MODULE = 'carddecks_marketplace'
VERSION = '16.0.1.31.0'
BACKUP_TABLE = 'carddecks_marketplace_view_arch_backup'

def _clean_arch(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name='ir_ui_view' AND column_name='arch_db'
    """)
    if not cr.fetchone():
        return
    cr.execute("""
        SELECT imd.name, v.id, v.arch_db::text
        FROM ir_model_data imd JOIN ir_ui_view v ON v.id = imd.res_id
        WHERE imd.module=%s AND imd.model='ir.ui.view'
          AND jsonb_typeof(v.arch_db)='object'
          AND v.arch_db ? 'en_US'
          AND (SELECT count(*) FROM jsonb_object_keys(v.arch_db)) > 1
    """, (MODULE,))
    rows = cr.fetchall()
    if not rows:
        _logger.info('%s arch translation migration: no stale translated arch; nothing to do.', MODULE)
        return
    cr.execute(f"""
        CREATE TABLE IF NOT EXISTS {BACKUP_TABLE} (
            id SERIAL PRIMARY KEY, module VARCHAR NOT NULL, xmlid VARCHAR NOT NULL,
            res_id INTEGER NOT NULL, migration_version VARCHAR NOT NULL,
            arch TEXT, backed_up_at TIMESTAMP NOT NULL DEFAULT NOW())
    """)
    for name, res_id, arch in rows:
        cr.execute(f"""
            INSERT INTO {BACKUP_TABLE} (module, xmlid, res_id, migration_version, arch)
            SELECT %s,%s,%s,%s,%s WHERE NOT EXISTS (
                SELECT 1 FROM {BACKUP_TABLE} b WHERE b.module=%s AND b.xmlid=%s
                AND b.res_id=%s AND b.migration_version=%s)
        """, (MODULE, name, res_id, VERSION, arch, MODULE, name, res_id, VERSION))
    cr.execute("""
        UPDATE ir_ui_view v
        SET arch_db = jsonb_build_object('en_US', v.arch_db->'en_US')
        FROM ir_model_data imd
        WHERE imd.res_id=v.id AND imd.module=%s AND imd.model='ir.ui.view'
          AND jsonb_typeof(v.arch_db)='object' AND v.arch_db ? 'en_US'
          AND (SELECT count(*) FROM jsonb_object_keys(v.arch_db)) > 1
    """, (MODULE,))
    _logger.info('%s arch translation migration: backed up and dropped stale translated arch for %s view(s): %s.',
                 MODULE, len(rows), ', '.join(sorted(r[0] for r in rows)))



def migrate(cr, version):
    _backfill(cr, version)
    _clean_arch(cr, version)
