# -*- coding: utf-8 -*-
"""Drop stale translated arch copies of carddecks_marketplace views.

Odoo stores translated view arch as JSONB per language. Module upgrades
refresh the en_US arch, but an old pt_PT (or other language) copy can stay
behind and keep rendering the old template -- this hid the PDF icon in
staging even though the installed template was current. These templates
handle Portuguese themselves (conditional text / *_pt inherited views), so
removing non-en_US arch copies is safe: rendering falls back to en_US arch.
Full arch JSON is backed up first.
"""
import logging
_logger = logging.getLogger(__name__)
MODULE = 'carddecks_marketplace'
VERSION = '16.0.1.25.0'
BACKUP_TABLE = 'carddecks_marketplace_view_arch_backup'

def migrate(cr, version):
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
