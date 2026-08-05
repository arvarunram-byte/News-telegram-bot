# -*- coding: utf-8 -*-
import asyncio
import logging
import os
import re
from datetime import datetime
from urllib.parse import quote_plus

import httpx
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
PORT = int(os.environ.get("PORT", 10000))
RENDER_BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "")

INDIAN_REGIONS = [
    ("North India", "Delhi Punjab Haryana Rajasthan Uttar Pradesh"),
    ("South India", "Karnataka Tamil Nadu Kerala Andhra Pradesh Telangana"),
    ("West India", "Maharashtra Gujarat Goa"),
    ("East India", "West Bengal Odisha Bihar Jharkhand"),
    ("North-East India", "Assam Manipur Meghalaya Nagaland Tripura Mizoram Arunachal Pradesh"),
    ("Central India", "Madhya Pradesh Chhattisgarh"),
]

CATEGORIES = [
    ("🌍 International", "international world news today"),
    ("🇮🇳 India National", "India national news today"),
]

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TRIGGER_PATTERNS = [
    r"what\s+update\s+today",
    r"today'?s?\s+update",
    r"news\s+today",
    r"what\s+happened\s+today",
    r"today'?s?\s+news",
    r"daily\s+brief",
    r"morning\s+brief",
    r"news\s+brief",
    r"top\s+news",
]


async def search_news(query, client):
    results = []
    try:
        url = "https://html.duckduckgo.com/html/"
        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }
        params = {"q": query}
        resp = await client.post(url, data=params, headers=headers, timeout=20)
        text = resp.text

        blocks = re.findall(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
            r'.*?<span[^>]*>(.*?)</span>',
            text,
            re.DOTALL,
        )
        seen_titles = set()
        import urllib.parse as up
        for raw_url, raw_title, raw_snippet in blocks:
            title = re.sub(r"<[^>]+>", "", raw_title).strip()
            snippet = re.sub(r"<[^>]+>", "", raw_snippet).strip()
            if "uddg=" in raw_url:
                m = re.search(r"uddg=([^&]+)", raw_url)
                if m:
                    raw_url = up.unquote(m.group(1))
            if title and title not in seen_titles:
                seen_titles.add(title)
                results.append({"title": title, "snippet": snippet, "url": raw_url})
            if len(results) >= 8:
                break
    except Exception as e:
        logger.warning("Search failed for '%s': %s", query, e)
    return results


async def gather_all_news():
    all_items = []
    seen_titles = set()

    async with httpx.AsyncClient() as client:
        tasks = []
        for category_name, search_query in CATEGORIES:
            today_str = datetime.utcnow().strftime("%B %d %Y")
            tasks.append((category_name, search_news(f"{search_query} {today_str}", client)))
        for region_name, region_query in INDIAN_REGIONS:
            tasks.append((f"📍 {region_name}", search_news(
                f"{region_name} news today {datetime.utcnow().strftime('%B %Y')}", client)))

        for category_name, coro in tasks:
            results = await coro
            for r in results:
                key = r["title"].lower()[:80]
                if key not in seen_titles and r["snippet"]:
                    seen_titles.add(key)
                    all_items.append({
                        "category": category_name,
                        "title": r["title"],
                        "snippet": r["snippet"],
                        "url": r["url"],
                    })

    def sort_key(item):
        cat = item["category"]
        if "International" in cat:
            return 0
        elif "India" in cat:
            return 1
        else:
            return 2
    all_items.sort(key=sort_key)
    return all_items[:20]


def format_news(items):
    if not items:
        return ("📰 *Daily News Briefing*\n\n"
                "Sorry, I couldn't fetch news right now. Please try again in a few minutes.")

    lines = [
        f"📰 *Daily News Briefing*\n"
        f"_{datetime.now().strftime('%A, %d %B %Y')}_\n"
        f"_{datetime.now().strftime('%I:%M %p')} IST_\n"
        f"━━━━━━━━━━━━━━━━━━━━\n",
    ]
    current_category = None
    for i, item in enumerate(items, 1):
        if item["category"] != current_category:
            current_category = item["category"]
            lines.append(f"\n*{current_category}*\n")
        snippet = item["snippet"]
        if len(snippet) > 200:
            snippet = snippet[:197] + "..."
        lines.append(f"*{i}.* {item['title']}")
        lines.append(f"   {snippet}")
        lines.append(f"   🔗 {item['url']}\n")
    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append(f"_Top {len(items)} stories • Auto-generated_")
    return "\n".join(lines)


async def start(update, context):
    await update.message.reply_text(
        "👋 *Welcome to Daily News Bot!*\n\n"
        "Send me:\n"
        "• `what update today`\n"
        "• `news today`\n"
        "• `what happened today`\n"
        "• `daily brief`\n\n"
        "You'll get the top 20 stories — international to local!",
        parse_mode="Markdown",
    )


async def handle_message(update, context):
    text = update.message.text
    if not text:
        return
    text_lower = text.lower().strip()
    matched = any(re.search(pattern, text_lower) for pattern in TRIGGER_PATTERNS)
    if not matched:
        await update.message.reply_text(
            'Send me *"what update today"* and I\'ll fetch the top 20 news! 🔍',
            parse_mode="Markdown",
        )
        return
    await update.message.reply_text("🔄 Fetching today's top news... this takes a few seconds.")
    try:
        items = await gather_all_news()
        message = format_news(items)
        if len(message) <= 4096:
            await update.message.reply_text(message, parse_mode="Markdown",
                                           disable_web_page_preview=True)
        else:
            chunks = []
            current = ""
            for line in message.split("\n"):
                if len(current) + len(line) + 1 > 4000:
                    chunks.append(current)
                    current = line + "\n"
                else:
                    current += line + "\n"
            if current:
                chunks.append(current)
            for chunk in chunks:
                await update.message.reply_text(chunk, parse_mode="Markdown",
                                               disable_web_page_preview=True)
                await asyncio.sleep(0.3)
    except Exception as e:
        logger.error("Error fetching news: %s", e)
        await update.message.reply_text(
            "⚠️ Something went wrong while fetching news. Please try again in a moment."
        )


async def help_command(update, context):
    await update.message.reply_text(
        'Just send *"what update today"* and I\'ll give you the top 20 news!\n\n'
        "Other triggers: `news today`, `what happened today`, `daily brief`, `top news`",
        parse_mode="Markdown",
    )


async def error_handler(update, context):
    logger.error("Exception: %s", context.error)


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is not set!")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    if RENDER_BASE_URL:
        webhook_url = f"{RENDER_BASE_URL}/{BOT_TOKEN}"
        logger.info("Setting webhook: %s", webhook_url)
        app.run_webhook(
            listen="0.0.0.0",
            port=PORT,
            url_path=BOT_TOKEN,
            webhook_url=webhook_url,
        )
    else:
        logger.info("Running in polling mode (local dev)")
        app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
