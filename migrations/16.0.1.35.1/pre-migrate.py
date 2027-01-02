# -*- coding: utf-8 -*-
"""Unlock invite-button view if marked noupdate, so fixed xpath loads."""
import logging
_logger = logging.getLogger(__name__)

def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE ir_model_data SET noupdate=FALSE
        WHERE module='carddecks_marketplace' AND model='ir.ui.view'
          AND name='deck_list_invite_friends'
          AND COALESCE(noupdate,FALSE)=TRUE
    """)
    _logger.info('carddecks_marketplace 35.1: unlocked %s noupdate view(s)', cr.rowcount)
