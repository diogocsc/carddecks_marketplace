# -*- coding: utf-8 -*-
"""Backfill listing_status='for_sale' ("À venda") for decks already
ticked "Put on sale" before the automatic sync existed, remembering
their previous status so unticking restores it. Idempotent."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'carddecks_deck'
          AND column_name IN ('listing_status',
                              'marketplace_previous_listing_status',
                              'marketplace_for_sale_credits',
                              'marketplace_for_sale')
    """)
    columns = {row[0] for row in cr.fetchall()}
    if not {'listing_status', 'marketplace_for_sale_credits'} <= columns:
        _logger.warning('For-sale status backfill skipped: columns %s',
                        columns)
        return
    on_sale = "marketplace_for_sale_credits"
    if 'marketplace_for_sale' in columns:
        on_sale = "(marketplace_for_sale_credits OR marketplace_for_sale)"
    if 'marketplace_previous_listing_status' in columns:
        cr.execute("""
            UPDATE carddecks_deck
               SET marketplace_previous_listing_status = listing_status
             WHERE %s
               AND listing_status IS NOT NULL
               AND listing_status <> 'for_sale'
               AND marketplace_previous_listing_status IS NULL
        """ % on_sale)
    cr.execute("""
        UPDATE carddecks_deck
           SET listing_status = 'for_sale'
         WHERE %s
           AND (listing_status IS NULL OR listing_status <> 'for_sale')
    """ % on_sale)
    _logger.info('For-sale status backfill: %s deck(s) set to for_sale',
                 cr.rowcount)
