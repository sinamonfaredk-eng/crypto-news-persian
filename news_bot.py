import os
import re
import json
import html
import time
import hashlib
import logging
import requests
import xml.etree.ElementTree as ET

from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

# ---------------- CONFIG ----------------

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

STATE_FILE = "state.json"
MAX_POSTS_PER_RUN = 8
MAX_AGE_HOURS = 24
POST_DELAY_SECONDS = 180

SOURCES = {
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
    "The Block": "https://www.theblock.co/rss.xml",
    "CryptoSlate": "https://cryptoslate.com/feed/",
}

HEADERS = {
    "User-Agent": "CryptoNewsPersianBot/1.0"
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)


# ---------------- CHECK SETTINGS ----------------

def check_settings():
    required = [
        GROQ_API_KEY,
        TELEGRAM_BOT_TOKEN,
        TELEGRAM_CHAT_ID
    ]

    if not all(required):
        raise RuntimeError(
            "One or more required GitHub Secrets are missing: "
            "GROQ_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID."
        )


# ---------------- STATE / DUPLICATE CONTROL ----------------

def load_state():
    if not os.path.exists(STATE_FILE):
        return {"seen": []}

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data.get("seen"), list):
            return {"seen": []}

        return data

    except Exception:
        logging.exception("Could not read state file.")
        return {"seen": []}


def save_state(state):
    state["seen"] = state["seen"][-3000:]

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)


def make_id(link, title):
    value = link or title
    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()


# ---------------- RSS READER ----------------

def local_name(tag):
    return tag.split("}")[-1].lower()


def child_text(element, names):
    for child in element:
        if local_name(child.tag) in names:
            return "".join(child.itertext()).strip()

    return ""


def parse_date(value):
    if not value:
        return None

    try:
        result = parsedate_to_datetime(value)

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result.astimezone(timezone.utc)

    except Exception:
        try:
            result = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

            if result.tzinfo is None:
                result = result.replace(tzinfo=timezone.utc)

            return result.astimezone(timezone.utc)

        except Exception:
            return None


def read_feed(source_name, feed_url):
    news = []

    try:
        response = requests.get(
            feed_url,
            headers=HEADERS,
            timeout=20
        )

        response.raise_for_status()

        root = ET.fromstring(response.content)

        for item in root.iter():
            if local_name(item.tag) not in ("item", "entry"):
                continue

            title = child_text(item, {"title"})
            link = child_text(item, {"link"})
            description = child_text(
                item,
                {"description", "summary", "content", "encoded"}
            )

            if not link:
                for child in item:
                    if local_name(child.tag) == "link":
                        link = child.attrib.get("href", "")
                        if link:
                            break

            published = child_text(
                item,
                {"pubdate", "published", "updated", "date"}
            )

            published_at = parse_date(published)

            if not title or not link:
                continue

            if not link.startswith(("https://", "http://")):
                continue

            # Ignore old news when a publication date is available.
            if published_at:
                age = datetime.now(timezone.utc) - published_at

                if age > timedelta(hours=MAX_AGE_HOURS):
                    continue

            news.append({
                "source": source_name,
                "title": title,
                "description": description[:2500],
                "link": link,
                "published": published or "",
                "published_at": published_at
            })

    except Exception:
        logging.exception("RSS error: %s", source_name)

    return news


# ---------------- BREAKING NEWS DETECTION ----------------

BREAKING_WORDS = [
    "breaking",
    "urgent",
    "hack",
    "hacked",
    "exploit",
    "sec approves",
    "etf approved",
    "etf rejected",
    "resigns",
    "bankruptcy",
    "lawsuit",
    "war",
    "ban",
    "banned",
    "launches",
    "listing",
    "delisting",
    "liquidation",
    "record high",
    "all-time high"
]


def is_breaking(title, description):
    text = (title + " " + description).lower()

    return any(
        word in text for word in BREAKING_WORDS
    )


# ---------------- GROQ NEWS WRITER ----------------

def create_persian_news(news):
    url = "https://api.groq.com/openai/v1/chat/completions"

    prompt = f"""
تو سردبیر یک رسانه حرفه‌ای اخبار ارز دیجیتال هستی.
وظیفه تو تهیه یک خبر فارسی کوتاه، دقیق و جذاب است.

اطلاعات خبر:
منبع: {news['source']}
عنوان اصلی: {news['title']}
متن موجود در RSS: {news['description']}

قوانین:
1. فقط از اطلاعات واقعی خبر استفاده کن و چیزی اختراع نکن.
2. خبر را مستقل و قابل فهم بنویس؛ مخاطب نباید برای فهم اصل خبر به مقاله اصلی مراجعه کند.
3. از تکرار مطالب خودداری کن.
4. از اغراق، شایعه و توصیه قطعی خرید و فروش پرهیز کن.
5. اگر اطلاعات یک بخش کافی نیست، آن بخش را حذف کن.
6. متن را با جمله کامل تمام کن.
7. کل خبر حدود 100 تا 150 کلمه فارسی باشد.

ساختار خروجی:

📰 تیتر:
یک تیتر فارسی کوتاه و جذاب.

📝 خلاصه خبر:
یک پاراگراف شامل اصل اتفاق و مهم‌ترین جزئیات، در 3 تا 5 جمله.

🔑 نکات کلیدی:
حداکثر 3 نکته کوتاه و غیرتکراری.

📊 تأثیر بر بازار:
فقط اگر خبر ارتباط واقعی با بازار دارد، در 1 یا 2 جمله تأثیر احتمالی آن را توضیح بده.

فقط متن نهایی فارسی را تولید کن.
از Markdown مانند ** و ## استفاده نکن.
"""

    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json"
        },
        json={
            "model": "openai/gpt-oss-120b",
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.2,
            "max_completion_tokens": 3000
        },
        timeout=90
    )

    response.raise_for_status()
    data = response.json()

    content = data["choices"][0]["message"]["content"].strip()

    if not content:
        raise RuntimeError("Groq returned an empty news summary.")

    return content


# ---------------- TELEGRAM PUBLISHER ----------------

def publish_to_telegram(text):
    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    )

    response = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        },
        timeout=30
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError("Telegram rejected the message.")

    return True


# ---------------- MAIN PROGRAM ----------------

def main():
    check_settings()

    state = load_state()
    seen = set(state["seen"])

    all_news = []

    logging.info("Starting crypto news collection...")
    logging.info("Previously saved news IDs: %s", len(seen))

    for source_name, feed_url in SOURCES.items():
        items = read_feed(source_name, feed_url)

        logging.info(
            "%s: %s news items found",
            source_name,
            len(items)
        )

        all_news.extend(items)

    # Sort by actual publication date when available.
    all_news.sort(
        key=lambda item: (
            item["published_at"] or datetime.min.replace(tzinfo=timezone.utc)
        ),
        reverse=True
    )

    logging.info("Total news after RSS/date filtering: %s", len(all_news))

    posted_count = 0
    duplicate_count = 0
    new_count = 0
    failed_count = 0

    for news in all_news:

        if posted_count >= MAX_POSTS_PER_RUN:
            break

        news_id = make_id(
            news["link"],
            news["title"]
        )

        if news_id in seen:
            duplicate_count += 1
            logging.info(
                "DUPLICATE SKIPPED | Source: %s | Published: %s | Title: %s | Link: %s",
                news["source"],
                news.get("published", "unknown"),
                news["title"],
                news["link"]
            )
            continue

        new_count += 1

        try:
            logging.info(
                "Processing new news: %s",
                news["title"]
            )

            persian_text = create_persian_news(news)

            if not persian_text:
                logging.warning(
                    "Groq returned empty text; skipping: %s",
                    news["title"]
                )
                failed_count += 1
                continue

            if is_breaking(
                news["title"],
                news["description"]
            ):
                persian_text = (
                    "🚨 خبر فوری / مهم\n\n" + persian_text
                )

            final_text = (
                html.escape(persian_text)
                + "\n\n"
                + "━━━━━━━━━━━━━━\n"
                + f"🗞 منبع: {html.escape(news['source'])}\n"
                + f'<a href="{html.escape(news["link"], quote=True)}">'
                + "🔗 مشاهده خبر اصلی</a>\n"
                + "#اخبار_ارز_ديجيتال"
            )

            publish_to_telegram(final_text)

            seen.add(news_id)
            state["seen"] = list(seen)
            save_state(state)

            posted_count += 1

            logging.info(
                "Successfully published: %s",
                news["title"]
            )

            # Wait only between successful posts, not after the last post.
            if posted_count < MAX_POSTS_PER_RUN:
                time.sleep(POST_DELAY_SECONDS)

        except Exception:
            failed_count += 1
            logging.exception(
                "Failed to process: %s",
                news["title"]
            )

    state["seen"] = list(seen)
    save_state(state)

    logging.info(
        "Finished. Published: %s | Duplicates: %s | New: %s | Failed: %s",
        posted_count,
        duplicate_count,
        new_count,
        failed_count
    )


if __name__ == "__main__":
    main()
