"""Tâches Celery pour le scraping automatisé."""
from .celery_app import celery_app
from .services.scraper import NewsScraper
from .services.data_fetcher import DataFetcher
from .database import SessionLocal
from .models import Ticker, OHLCV
from datetime import datetime, timezone
import asyncio


def save_brvm_close(db, tickers, day=None):
    """Enregistre la clôture du jour (une ligne par titre et par jour, réécrite si relancée)."""
    day = day or datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    for t in tickers:
        if not db.get(Ticker, t['symbol']):
            db.add(Ticker(symbol=t['symbol'], name=t['name'], currency='XOF'))
        db.query(OHLCV).filter(OHLCV.symbol == t['symbol'], OHLCV.date == day).delete()
        # high/low laissés vides : brvm.org ne les publie pas sur cette page
        db.add(OHLCV(symbol=t['symbol'], date=day, open=t['open'], close=t['price'], volume=t['volume']))
    db.commit()
    return len(tickers)

@celery_app.task
def scrape_news_task():
    """Scrape les news toutes les 2 heures."""
    async def run():
        db = SessionLocal()
        scraper = NewsScraper(db)
        try:
            count = await scraper.scrape_all()
            return f"Scraped {count} news items"
        finally:
            await scraper.close()
            db.close()
    return asyncio.run(run())

@celery_app.task
def update_brvm_daily_task():
    """Met à jour les cours BRVM tous les jours à 18h."""
    async def run():
        db = SessionLocal()
        fetcher = DataFetcher()
        try:
            tickers = await fetcher.fetch_brvm_tickers()
            saved = save_brvm_close(db, tickers)
            return f"Updated {saved} BRVM tickers"
        finally:
            await fetcher.close()
            db.close()
    return asyncio.run(run())
