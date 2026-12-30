# -*- coding: utf-8 -*-
{
    "name": "Card Decks Marketplace",
    "version": "16.0.1.30.0",
    "author": "Diogo Cordeiro",
    "summary": "Sell decks for credits (phase 1) or via Stripe Connect with platform commission",
    "category": "Website",
    "depends": [
        "website",
        "portal",
        "carddecks",
        "carddecks_game",
        "subscription_plans",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "views/website_templates.xml",
        "views/credit_templates.xml",
        "data/credit_cron.xml",
        "views/credits_templates.xml",
        "views/marketplace_views.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "carddecks_marketplace/static/src/css/marketplace.css",
            "carddecks_marketplace/static/src/js/marketplace_checkout.js",
        ],
    },
    "installable": True,
    "application": False,
    "license": "LGPL-3",
}

