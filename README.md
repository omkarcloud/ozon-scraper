# 🛒 Ozon Scraper

Ozon Scraper is a **free and open-source** scraper that gets you **unlimited** detailed Ozon data for free.

## ✨ What Can I Get?

- 🛍️ **Full details on any of Ozon's millions of products** — card & regular prices, stock, every spec, every variant, videos, seller & the size fit of clothes
- 🔍 **Search & browse all 29 departments** — sort by price, rating or discount, with price filters, brands & sellers
- ⭐ **Every review & buyer question** — photos, videos, pros & cons, rating breakdown & seller answers
- 🏪 **Full seller & brand profiles** — ratings, orders, followers, legal entity & every storefront product

## 🎥 Example: A Full Ozon Product

```json
{
  "sku": 634752702,
  "name": "Колье на шею из серебра 925 пробы с фианитами",
  "link": "https://www.ozon.ru/product/kole-na-sheyu-iz-serebra-925-proby-s-fianitami-634752702/",
  "brand": { "name": "SOKOLOV", "id": 136571558, "is_verified": true, "is_original": false },
  "category": { "id": 39633, "name": "Колье и ожерелья", "link": "https://www.ozon.ru/category/serebryanye-kole-i-ozherelya-39633/" },
  "price": { "amount": 2295, "card_amount": 2110, "original_amount": 4780, "discount_percent": 55, "currency": "RUB" },
  "is_available": true,
  "rating": 4.9,
  "reviews_count": 1968,
  "questions_count": 31,
  "image": "https://ir-20.ozone.ru/s3/multimedia-1-y/7118704546.jpg",
  "videos": [
    { "link": "https://v-1.ozone.ru/vod/video-67/01JSPQNAT21V49SSMW4FZW42B2/asset_2_h264.mp4?type=pdp", "cover": "https://ir-20.ozone.ru/s3/video-67/01JSPQNAT21V49SSMW4FZW42B2/cover/cover.jpg" }
  ],
  "description": "Колье на шею из серебра 925 пробы с фианитами от бренда SOKOLOV это стильное и элегантное украшение...",
  "characteristics": [
    { "key": "Gem", "name": "Вставка", "values": ["Фианит"] },
    { "key": "Country", "name": "Страна-изготовитель", "values": ["Россия"] }
  ],
  "variants": [
    { "name": "Размер изделия", "key": "RingSize", "options_count": 2, "options": [{ "sku": 1692981236, "value": "38-42", "price": 2110, "is_available": true }] }
  ],
  "seller": { "id": 114043, "name": "SOKOLOV", "rating": 4.9, "orders_count": 10500000, "legal_name": "АО \"ЛАКСА ТРЕЙДИНГ\"", "registration_number": "1207700478259" },
  "labels": ["Постоплата", "Цена что надо"],
  "hashtags": ["#колье_женское", "#колье_серебро_925"]
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free Ozon Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/ozon-scraper
cd ozon-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/products/details?product=634752702"
```

```json
{
  "sku": 634752702,
  "name": "Колье на шею из серебра 925 пробы с фианитами",
  "link": "https://www.ozon.ru/product/kole-na-sheyu-iz-serebra-925-proby-s-fianitami-634752702/",
  "brand": { "name": "SOKOLOV", "id": 136571558, "is_verified": true, "is_original": false },
  "category": { "id": 39633, "name": "Колье и ожерелья" },
  "price": { "amount": 2295, "card_amount": 2110, "original_amount": 4780, "discount_percent": 55, "currency": "RUB" },
  "is_available": true,
  "rating": 4.9,
  "reviews_count": 1968,
  "questions_count": 31,
  "characteristics": [
    { "key": "MetalSample", "name": "Проба", "values": ["925"] },
    { "key": "CoverAdornment", "name": "Покрытие", "values": ["Родирование"] }
  ],
  "seller": { "id": 114043, "name": "SOKOLOV", "rating": 4.9, "orders_count": 10500000 }
}
```

All 10 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

10 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Product Details | `/products/details` | Prices, stock, specs, every variant, size fit and seller in one call |
| Search Products | `/products/search` | 8–36 products per page, sortable, with price filters |
| Search Suggestions | `/search/suggestions` | Typeahead phrases plus matching categories and brands |
| Product Reviews | `/products/reviews` | 30 reviews per page with photos, videos, pros and cons |
| Product Questions | `/products/questions` | Buyer questions with their answers, 10 per page |
| Category Products | `/categories/products` | Products from any category, sortable, with price filters |
| Categories | `/categories/list` | Top-level departments, or any category's full subcategory list |
| Brand Products | `/brands/products` | Any brand's products, plus its logo and follower count |
| Seller Details | `/sellers/details` | Rating, reviews, orders, followers, legal entity and verified brands |
| Seller Products | `/sellers/products` | Any seller's storefront products, searchable |

## 🔍 Exploring Parameters

The same API is hosted on Omkar Cloud, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Try the endpoints in the playground](https://www.omkar.cloud/tools/ozon-scraper/playground?utm_source=github&utm_medium=readme&utm_campaign=ozon-scraper&utm_content=exploring-parameters). Every parameter is pre-filled, so you see real data in one click. No sign-up needed.
2. [Sign up free](https://www.omkar.cloud/auth/sign-up?redirect=/tools/ozon-scraper/playground&utm_source=github&utm_medium=readme&utm_campaign=ozon-scraper&utm_content=exploring-parameters-sign-up) for 1,000 calls every month, no credit card.
3. Open the **Code** tab, copy the code, replace `https://ozon-scraper.omkar.cloud` with `http://localhost:8000` and drop the `API-Key` header. It now runs against your local API.

```python
import requests

# copied from the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/products/details",
    params={"product": "634752702"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about Ozon Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/ozon-scraper-github-whatsapp)

[![Ask Us by Email about Ozon Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20Ozon%20Scraper%20API&body=I%20need%20help%20using%20the%20Ozon%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/ozon-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/ozon-scraper)
