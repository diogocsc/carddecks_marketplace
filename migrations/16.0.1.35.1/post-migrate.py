# -*- coding: utf-8 -*-
"""Drop stale translated arch of invite view; PT/EN handled in template."""
import logging
_logger = logging.getLogger(__name__)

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
        UPDATE ir_ui_view v
        SET arch_db=jsonb_build_object('en_US', v.arch_db->'en_US')
        FROM ir_model_data imd
        WHERE imd.res_id=v.id AND imd.module='carddecks_marketplace'
          AND imd.model='ir.ui.view' AND imd.name='deck_list_invite_friends'
          AND jsonb_typeof(v.arch_db)='object' AND v.arch_db ? 'en_US'
          AND (SELECT count(*) FROM jsonb_object_keys(v.arch_db))>1
    """)
    _logger.info('carddecks_marketplace 35.1: cleaned %s translated arch(s)', cr.rowcount)
