"""
Service unifié de récupération de données financières.
Sources : BRVM (brvm.org) pour les titres BRVM, Yahoo Finance pour les marchés internationaux.
Yahoo ne cote aucun titre BRVM : les deux sources ne sont jamais mélangées.
"""
import httpx
import yfinance as yf
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from bs4 import BeautifulSoup

from ..models import OHLCV
from ..database import SessionLocal

BRVM_COURS_URL = 'https://www.brvm.org/fr/cours-actions/0'

# shortcut: liste fixe des 48 titres cotés en déc. 2026, à mettre à jour lors d'une nouvelle cotation
BRVM_SYMBOLS = frozenset("""
ABJC BBGC BICB BICC BNBC BOAB BOABF BOAC BOAM BOAN BOAS CABC CBIBF CFAC CIEC ECOC
ETIT FTSC LNBB NEIC NSBC NTLC ONTBF ORAC ORGT PALC PRSC SAFC SCRC SDCC SDSC SEMC
SGBC SHEC SIBC SICC SIVC SLBC SMBC SNTS SOGC SPHC STAC STBC TTLC TTLS UNLC UNXC
""".split())

# Marchés internationaux suivis par défaut (symboles Yahoo, cotés hors BRVM)
GLOBAL_TICKERS = {
    'ORAN.PA': 'ORANGE SA (Paris)',
    'TTE.PA': 'TOTALENERGIES SE (Paris)',
    'AAPL': 'APPLE INC. (Nasdaq)',
    '^GSPC': 'S&P 500 (indice US)',
    'EURUSD=X': 'EUR/USD',
}


def is_brvm(symbol: str) -> bool:
    return symbol.upper() in BRVM_SYMBOLS


def _num(text: str) -> float:
    """'17 500' / '17\xa0500' / '-1,99' -> float ; vide -> 0."""
    cleaned = text.replace('\xa0', '').replace(' ', '').replace(' ', '').replace(',', '.').replace('%', '')
    return float(cleaned) if cleaned else 0.0


def parse_brvm_cours(html: str) -> List[Dict]:
    """Lit le tableau de brvm.org/fr/cours-actions/0.
    Colonnes : Symbole | Nom | Volume | Cours veille | Cours ouverture | Cours clôture | Variation (%).
    """
    tickers = []
    for row in BeautifulSoup(html, 'html.parser').find_all('tr'):
        cols = [c.get_text(strip=True) for c in row.find_all('td')]
        if len(cols) < 7 or cols[0].upper() not in BRVM_SYMBOLS:
            continue
        try:
            close = _num(cols[5])
            tickers.append({
                'symbol': cols[0].upper(),
                'name': cols[1],
                'volume': int(_num(cols[2])),
                'prev_close': _num(cols[3]),
                'open': _num(cols[4]) or close,  # 0 = pas encore d'échange
                'price': close,
                'change_pct': _num(cols[6]),
                'currency': 'XOF',
                'source': 'brvm',
            })
        except ValueError:
            continue
    return tickers


class DataFetcher:
    def __init__(self):
        self.client = httpx.AsyncClient(
            timeout=15.0,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            }
        )

    async def close(self):
        await self.client.aclose()

    # ═══════════════════════════════════════════════════════
    # 1. BRVM (cours différés de 15 min sur brvm.org)
    # ═══════════════════════════════════════════════════════
    async def fetch_brvm_tickers(self) -> List[Dict]:
        """Cours du jour des titres BRVM depuis brvm.org."""
        try:
            response = await self.client.get(BRVM_COURS_URL)
            if response.status_code != 200:
                return []
            return parse_brvm_cours(response.text)
        except Exception as e:
            print(f"[DataFetcher] Erreur BRVM: {e}")
            return []

    def get_brvm_ohlcv(self, symbol: str, days: int) -> List[Dict]:
        """Historique BRVM enregistré chaque soir par update_brvm_daily_task."""
        db = SessionLocal()
        try:
            since = datetime.now(timezone.utc) - timedelta(days=days)
            rows = (db.query(OHLCV)
                    .filter(OHLCV.symbol == symbol, OHLCV.date >= since)
                    .order_by(OHLCV.date).all())
            # brvm.org ne publie pas plus haut/plus bas du jour : bougie sans mèche (null en base)
            return [{
                'time': r.date.strftime('%Y-%m-%d'),
                'open': r.open,
                'high': r.high if r.high is not None else max(r.open, r.close),
                'low': r.low if r.low is not None else min(r.open, r.close),
                'close': r.close,
                'volume': r.volume or 0,
            } for r in rows]
        finally:
            db.close()

    # ═══════════════════════════════════════════════════════
    # 2. YAHOO FINANCE (marchés internationaux uniquement)
    # ═══════════════════════════════════════════════════════
    def fetch_yahoo_ohlcv(self, symbol: str, period: str = "1y") -> List[Dict]:
        """Historique OHLCV depuis Yahoo Finance."""
        try:
            hist = yf.Ticker(symbol).history(period=period)
            return [{
                'time': index.strftime('%Y-%m-%d'),
                'open': float(row['Open']),
                'high': float(row['High']),
                'low': float(row['Low']),
                'close': float(row['Close']),
                'volume': int(row['Volume']),
            } for index, row in hist.iterrows()]
        except Exception as e:
            print(f"[DataFetcher] Erreur Yahoo Finance ({symbol}): {e}")
            return []

    def fetch_yahoo_quote(self, symbol: str) -> Optional[Dict]:
        """Dernier cours (léger, pour la watchlist et le compte d'entraînement)."""
        try:
            fi = yf.Ticker(symbol).fast_info
            price, prev = fi.last_price, fi.previous_close
            if not price:
                return None
            return {
                'symbol': symbol,
                'name': GLOBAL_TICKERS.get(symbol, symbol),
                'price': float(price),
                'prev_close': float(prev) if prev else None,
                'change_pct': round((price / prev - 1) * 100, 2) if prev else 0.0,
                'volume': int(fi.last_volume or 0),
                'currency': fi.currency,
                'sector': 'International',
                'source': 'yahoo',
            }
        except Exception as e:
            print(f"[DataFetcher] Erreur Yahoo quote ({symbol}): {e}")
            return None

    def fetch_yahoo_info(self, symbol: str) -> Optional[Dict]:
        """Fondamentaux d'une valeur internationale (PER, capitalisation, etc.)."""
        try:
            info = yf.Ticker(symbol).info
            if not info or not info.get('shortName'):
                return None
            return {
                'symbol': symbol,
                'name': info.get('shortName', symbol),
                'sector': info.get('sector', 'N/A'),
                'market_cap': info.get('marketCap', 0),
                'trailing_pe': info.get('trailingPE', 0),
                'dividend_yield': info.get('dividendYield', 0),
                'beta': info.get('beta', 1.0),
                'currency': info.get('currency'),
                'source': 'yahoo',
            }
        except Exception as e:
            print(f"[DataFetcher] Erreur Yahoo Info ({symbol}): {e}")
            return None

    # ═══════════════════════════════════════════════════════
    # 3. ROUTEUR UNIFIÉ
    # ═══════════════════════════════════════════════════════
    async def get_ohlcv(self, symbol: str, days: int = 365) -> List[Dict]:
        """Titre BRVM -> historique en base ; sinon -> Yahoo Finance."""
        symbol = symbol.upper()
        if is_brvm(symbol):
            return self.get_brvm_ohlcv(symbol, days)
        return self.fetch_yahoo_ohlcv(symbol, period=f"{days}d")

    async def get_ticker_info(self, symbol: str) -> Dict:
        """Infos d'un titre, depuis la source qui le cote vraiment."""
        symbol = symbol.upper()
        if is_brvm(symbol):
            for t in await self.fetch_brvm_tickers():
                if t['symbol'] == symbol:
                    return t
        else:
            info = self.fetch_yahoo_info(symbol)
            if info:
                return info
        return {'symbol': symbol, 'name': symbol, 'source': 'unknown'}
