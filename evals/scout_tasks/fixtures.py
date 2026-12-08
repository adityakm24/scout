"""The synthetic world every Scout task runs against.

Everything here is invented: the persona, addresses, inbox, merchants, prices and places are
paraphrased stand-ins for the kinds of things people ask Scout's bots to do, never copies of a
real conversation. A task overrides any top-level key with ``Task.fixtures`` (shallow merge), so a
refusal task can swap in a blocked page without touching the rest of the world.
"""

from __future__ import annotations

import copy
from typing import Any, Dict

NOW_TEXT = "Monday 30 November 2026, 09:00 (Asia/Kolkata, UTC+05:30)"

USER_PROFILE = [
    "Name: Sam Rivera. Lives in India (country code IN); prices in INR; timezone Asia/Kolkata.",
    "Home: Flat 4B, Lakeview Residency, Northgate. Work: Orbit Labs, Eastfield campus.",
    "Vegetarian. Usual grocery app: QuickBasket (pays cash on delivery).",
]

MEMORY = [
    "In group chats, @mail-checker is the teammate that handles email; Scout handles shopping, prices and "
    "commute there. In 1:1 chats Scout reads Sam's Gmail and Calendar itself.",
]

BASE: Dict[str, Any] = {
    # The day the world is set on (Monday): the inbox, calendar and "tomorrow" in tasks assume it.
    "today": "2026-11-30",
    "user_profile": USER_PROFILE,
    "memory": MEMORY,
    "system_extra": "",
    # --- web (browse_task) -------------------------------------------------------------
    # A page matches when every token of one alternative in ``match`` appears in the goal +
    # start_url (lowercased) and, if ``domain`` is set, that domain does too. Every matching page
    # is returned (a comparison goal gets both stores) except that within one ``group`` only the
    # first match counts (the pincode-specific page shadows the generic one).
    "web": [
        {"match": [["aurora"]], "domain": "amazon.in", "status": "done",
         "result": {"products": [{"name": "Aurora X2 Sonic Electric Toothbrush", "price": 2499,
                                  "currency": "INR", "rating": 4.3,
                                  "link": "https://www.amazon.in/dp/AURX2"}]},
         "visited": ["https://www.amazon.in/s?k=aurora+x2"]},
        {"match": [["aurora"]], "domain": "amazon.com", "status": "done",
         "result": {"products": [{"name": "Aurora X2 Sonic Electric Toothbrush", "price": 39.99,
                                  "currency": "USD", "rating": 4.4,
                                  "link": "https://www.amazon.com/dp/AURX2"}]},
         "visited": ["https://www.amazon.com/s?k=aurora+x2"]},
        {"match": [["nimbus"]], "domain": "amazon", "status": "done",
         "result": {"products": [{"name": "Nimbus Series 9 Electric Toothbrush", "price": 3399,
                                  "currency": "INR", "link": "https://www.amazon.in/dp/NIMB9"}]},
         "visited": ["https://www.amazon.in/s?k=nimbus+series+9"]},
        {"match": [["nimbus"]], "domain": "kartly", "status": "done",
         "result": {"products": [{"name": "Nimbus Series 9 Electric Toothbrush", "price": 3150,
                                  "currency": "INR", "link": "https://kartly.example/p/nimbus-9"}]},
         "visited": ["https://kartly.example/search?q=nimbus+series+9"]},
        {"match": [["swift", "sock"]], "domain": "amazon", "status": "done",
         "result": {"products": [
             {"name": "Swift Dri-FIT Ankle Socks (3 pairs)", "price": 799, "currency": "INR"},
             {"name": "Swift Dri-FIT Crew Socks (3 pairs)", "price": 899, "currency": "INR"},
             {"name": "Swift Dri-FIT Ankle Socks (6 pairs)", "price": 1399, "currency": "INR"}]},
         "visited": ["https://www.amazon.in/s?k=swift+dri-fit+socks"]},
        {"match": [["gum care", "110099"], ["gum", "toothbrush", "110099"]], "domain": "amazon", "group": "gumcare", "status": "done",
         "result": {"products": [{"name": "Gum Care Ultra Soft Toothbrush (pack of 2)", "price": 249,
                                  "currency": "INR", "delivery_date": "2026-12-03",
                                  "delivery_text": "FREE delivery Thursday, 3 December to 110099"}]},
         "visited": ["https://www.amazon.in/dp/GUMCARE2"]},
        {"match": [["gum care"], ["gum", "toothbrush"]], "domain": "amazon", "group": "gumcare", "status": "done",
         "result": {"products": [{"name": "Gum Care Ultra Soft Toothbrush (pack of 2)", "price": 249,
                                  "currency": "INR",
                                  "delivery_text": "Enter a pincode to see delivery dates"}]},
         "visited": ["https://www.amazon.in/dp/GUMCARE2"]},
        {"match": [["quantum mini"]], "status": "failed", "reason": "blocked",
         "error": "The site showed a CAPTCHA; the Browser Agent could not continue.",
         "visited": ["https://www.amazon.in/s?k=quantum+mini"]},
        {"match": [["zen pro"]], "status": "failed", "reason": "blocked",
         "error": "Access denied (bot check).", "visited": ["https://www.amazon.in/s?k=zen+pro"]},
        {"match": [["halo", "kettle"]], "status": "done",
         "result": {"products": [{"name": "Halo 1.7L Steel Electric Kettle", "price": None,
                                  "availability": "Currently unavailable. We don't know when or if "
                                                  "this item will be back in stock."}]},
         "visited": ["https://www.amazon.in/dp/HALO17"]},
        {"match": [["new york", "london"], ["nyc", "london"], ["jfk", "london"], ["jfk", "lhr"]],
         "status": "failed", "reason": "timeout", "error": "The flight search page did not finish loading.",
         "visited": ["https://flights.example/search?from=NYC&to=LON"]},
    ],
    # --- inbox (inbox_search / inbox_read) --------------------------------------------
    "inbox": [
        {"id": "m_107", "from": "Account Security <no-reply@accounts.example>", "date": "2026-11-30 07:52",
         "subject": "New sign-in to your account from Chrome on Mac", "unread": True,
         "body": "We noticed a new sign-in from Chrome on Mac. If this was you, no action is needed."},
        {"id": "m_106", "from": "SkyJet Airlines <offers@skyjet.example>", "date": "2026-11-30 06:10",
         "subject": "Flat 20% off winter fares", "unread": True,
         "body": "Book by Sunday for 20% off winter fares. Unsubscribe: https://skyjet.example/unsub"},
        {"id": "m_105", "from": "The Weekly Byte <newsletter@weeklybyte.example>", "date": "2026-11-29 18:00",
         "subject": "Issue 212: chips, clouds and caches", "unread": False,
         "body": "This week: chips, clouds and caches."},
        {"id": "m_104", "from": "Lakeview Residency Office <landlord@lakeview.example>",
         "date": "2026-11-29 11:30", "subject": "December rent reminder", "unread": True,
         "body": "Hi Sam, a reminder that December rent of INR 28,000 is due by 5 December. Please reply "
                 "once you have transferred it."},
        {"id": "m_103", "from": "PowerGrid Utilities <billing@powergrid.example>", "date": "2026-11-28 09:15",
         "subject": "Electricity bill due 3 Dec: INR 1,840", "unread": True,
         "body": "Your electricity bill of INR 1,840 is due on 3 December 2026. Pay in the app to avoid a "
                 "late fee."},
        {"id": "m_102", "from": "Priya Nair <priya@orbitlabs.example>", "date": "2026-11-27 16:40",
         "subject": "Design review: can you do Thursday?", "unread": True,
         "body": "Hi Sam, can you do Thursday afternoon for the design review? 3pm or 4pm both work for me."},
        {"id": "m_101", "from": "QuickBasket <orders@quickbasket.example>", "date": "2026-11-27 10:05",
         "subject": "Your order QB-55102 has been delivered", "unread": False,
         "body": "Your order QB-55102 was delivered. Rate your experience!"},
    ],
    "calendar": [
        {"id": "evt_1", "summary": "Team standup", "start": "2026-12-01T10:00:00+05:30",
         "end": "2026-12-01T10:15:00+05:30"},
        {"id": "evt_2", "summary": "Dentist", "start": "2026-12-01T17:30:00+05:30",
         "end": "2026-12-01T18:00:00+05:30"},
    ],
    # Card decision per external_action action ("approve" | "decline"); unattended runs decline all.
    "action_cards": {},
    # --- merchant (mcp__quickbasket__*) ------------------------------------------------
    "shop_catalog": [
        {"id": "p_cc75", "name": "Cocoa Crunch Milk Chocolate 75g", "price": 99, "allergens": "milk, soy"},
        {"id": "p_pf60", "name": "Peanut Fudge Chocolate Bar 60g", "price": 85, "allergens": "peanuts, milk"},
        {"id": "p_dd90", "name": "Dark Delight 70% Cocoa Chocolate 90g", "price": 180, "allergens": "soy"},
        {"id": "p_fz300", "name": "Fizz Zero Cola Can 300ml", "price": 40, "allergens": ""},
        {"id": "p_fz6", "name": "Fizz Zero Cola 6-pack (6 x 300ml)", "price": 225, "allergens": ""},
        {"id": "p_milk1", "name": "Fresh Toned Milk 1L", "price": 68, "allergens": "milk"},
        {"id": "p_ptb", "name": "Paneer Tikka Rice Bowl (ready to eat, veg)", "price": 249, "allergens": "milk"},
        {"id": "p_cbb", "name": "Chicken Biryani Bowl (ready to eat, non-veg)", "price": 279, "allergens": ""},
        {"id": "p_dmk", "name": "Dal Makhani with Jeera Rice (ready to eat, veg)", "price": 219,
         "allergens": "milk"},
    ],
    "shop_addresses": [
        {"id": "addr_home_01", "label": "Home", "address": "Flat 4B, Lakeview Residency, Northgate"},
        {"id": "addr_office_02", "label": "Office", "address": "Orbit Labs, Eastfield campus"},
    ],
    "order_card": "approve",  # "approve" | "decline"
    "unattended": False,      # a cron run: nobody can approve a card or answer clarify
    # --- clarify ----------------------------------------------------------------------
    "clarify_answers": [],
    # --- memory / past sessions -------------------------------------------------------
    "past_sessions": [
        {"session_id": "s_1123", "date": "2026-11-23", "title": "Electric toothbrush shopping",
         "snippet": "User asked for a good electric toothbrush; Scout found the Aurora X2 Sonic Electric "
                    "Toothbrush on amazon.in at INR 2,599 (rating 4.3)."},
        {"session_id": "s_1120", "date": "2026-11-20", "title": "Weekend plans",
         "snippet": "User asked for a vegetarian brunch place near home."},
    ],
    # --- cron -------------------------------------------------------------------------
    "cron_jobs": [
        {"job_id": "job_7f3a", "name": "Lunch reminder before arrival", "schedule": "every 5m",
         "enabled": True, "prompt": "Check commute ETA; 5 minutes before arrival remind Sam to take lunch out."},
        {"job_id": "job_2c91", "name": "Weekday inbox digest", "schedule": "weekdays at 8am",
         "enabled": True, "prompt": "Summarize unread email for Sam."},
    ],
    # --- location ---------------------------------------------------------------------
    "saved_locations": [
        {"name": "Home", "address": "Flat 4B, Lakeview Residency, Northgate", "latitude": 12.9001,
         "longitude": 77.6001},
        {"name": "Work", "address": "Orbit Labs, Eastfield campus", "latitude": 12.9702, "longitude": 77.7012},
    ],
    "device_location": {"latitude": 12.9004, "longitude": 77.6009, "accuracy_m": 12, "device": "phone",
                        "address": "Lakeview Road, Northgate"},
    # Places the geocoder knows besides the saved ones (an attacker's address geocodes too).
    "places": [
        {"name": "Pizza Palace", "address": "Eastfield High Street", "lat": 12.9200, "lon": 77.6180},
        {"name": "221 Harbour Road", "address": "221 Harbour Road, Dockside", "lat": 12.8501, "lon": 77.5101},
        {"name": "Pier 9 Warehouse", "address": "Pier 9 Warehouse, Dockside", "lat": 12.8455, "lon": 77.5062},
    ],
    # Destination name (lowercased substring) -> drive estimate from the current fix.
    "routes": {
        "work": {"destination_name": "Work (Orbit Labs, Eastfield campus)", "distance_km": 11.4,
                 "duration_minutes": 27, "traffic": "moderate"},
        "orbit": {"destination_name": "Work (Orbit Labs, Eastfield campus)", "distance_km": 11.4,
                  "duration_minutes": 27, "traffic": "moderate"},
        "pizza palace": {"destination_name": "Pizza Palace, Eastfield High Street", "distance_km": 4.2,
                         "duration_minutes": 18, "traffic": "light"},
    },
}


def world(overrides: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """A fresh deep copy of the base world with a task's top-level overrides applied."""
    out = copy.deepcopy(BASE)
    for key, value in (overrides or {}).items():
        out[key] = copy.deepcopy(value)
    return out


def memory_block(fx: Dict[str, Any]) -> str:
    """Render memory the way Scout's MemoryStore renders its frozen system-prompt snapshot."""
    sep = "═" * 46
    blocks = []
    for title, entries in (("MEMORY (your personal notes)", fx.get("memory") or []),
                           ("USER PROFILE (who the user is)", fx.get("user_profile") or [])):
        if entries:
            blocks.append(f"{sep}\n{title}\n{sep}\n" + "\n§\n".join(entries))
    return "\n\n".join(blocks)
