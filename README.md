# carddecks_marketplace

Sell decks on Relational Games. Phase 1 (29 Dec 2026): sale for platform credits. The older euro/Stripe Connect path remains in the code but is
not the focus.

## Credits (owned here since 16.0.1.23.0)
Account/balance/moves (historical model names
`carddecks.ai.credit.*`, tables unchanged), Stripe packs
500/€4.99 and 1500/€11.99, `/credits` page with visitor signup
(legacy `/ai/credits*` routes kept), premium 1,000/month allowance
cron, backend Marketplace > Credit Accounts. carddecks_ai depends
on this module and debits the same balance for generation.
Upgrade sequence (staging, then production):
`./upgrade_module.sh carddecks_marketplace carddecks_ai`

## Phase 1 rules

- Only premium creators can sell; deck must be public and approved.
- Price tiers: 50 / 100 / 200 / 300 / 500 credits.
- Creator receives 80% of the price in credits; 20% commission is
  destroyed (credits are not money, not refundable, not convertible).
- Buyer gets permanent access to play/listen (not an editable copy).
  A deck that was free before being put on sale is only accessible to
  buyers (plus owner/admin) afterwards; the 3-card preview stays public.
- Premium users buy with the credits they already have.
- 700 credits = 1 month of premium, max 3 months per exchange
  (`/credits` exchange box).
- If the creator's premium expires, sales are suspended; existing
  buyers keep access.
- Ticking "Put on sale" (credits or euros, website or backend)
  automatically sets the deck's listing status to "À venda"
  (`for_sale`). Unticking the last sale box restores the listing
  status the deck had before going on sale (stored in
  `marketplace_previous_listing_status`; fallback: Private if not
  public, Listed (Premium) for premium decks, else Listed (Free)).
  Buyers keep their access either way.
- Play rewards for creators: designed, deferred.
- Euro sale UI is hidden (editor "Preço de venda (€)", My Decks euro
  price, backend euro columns, public euro buy CTA) while euro sale
  is unavailable; fields, data and the euro checkout flow are kept.

## Testing a purchase (needs a second account)

The full purchase flow cannot be verified with the seller's own account
(the owner sees "Your deck, on sale" and cannot buy it). To test in
staging:

1. Seller (premium): open the deck editor, "Sell this deck for
   credits" box, tick "Put on sale", pick a price, save. Deck must be
   public + approved.
2. Create a second test account (different email) in staging, or use
   an existing non-owner account. Give it credits in the backend:
   Marketplace > Credit Accounts > set Balance (e.g. 1000).
3. As the buyer: `/decks` shows the price badge and "Buy for N
   credits" (no Free badge); deck page shows the same plus the
   preview-end buy box. Confirm on `/deck/<id>/buy-credits`.
4. Check: buyer balance debited N, seller credited 80% of N
   (Marketplace > Credit Accounts, moves with reasons
   `marketplace_buy:<deck_id>` / `marketplace_sale:<deck_id>`),
   purchase in Marketplace > Purchases, buyer can play/listen, deck
   appears under My Decks > Purchased and `/my/purchased`, seller
   receives the sale email.
5. Also check insufficient balance (balance < price shows the
   shortfall and links to `/credits`) and signed-out view (price
   visible, buy redirects to login and back).
