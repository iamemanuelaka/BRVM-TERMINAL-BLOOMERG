from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Optional
from ..services.data_fetcher import DataFetcher, GLOBAL_TICKERS

router = APIRouter(prefix="/api/v1/market", tags=["market"])

# Instance unique du fetcher
fetcher = DataFetcher()

@router.on_event("shutdown")
async def shutdown_event():
    await fetcher.close()

@router.get("/tickers")
async def list_tickers():
    """Titres BRVM (brvm.org, différé 15 min) puis marchés internationaux (Yahoo Finance)."""
    brvm_data = await fetcher.fetch_brvm_tickers()
    global_data = [q for q in (fetcher.fetch_yahoo_quote(s) for s in GLOBAL_TICKERS) if q]
    return brvm_data + global_data

@router.get("/{symbol}/ohlcv")
async def get_ohlcv(
    symbol: str,
    days: int = Query(365, ge=1, le=3650, description="Nombre de jours d'historique")
):
    """
    Récupère l'historique OHLCV pour un symbole.
    Utilise Yahoo Finance pour l'entraînement (données riches) ou la BRVM.
    """
    data = await fetcher.get_ohlcv(symbol.upper(), days=days)
    
    if not data:
        raise HTTPException(status_code=404, detail=f"Aucune donnée trouvée pour {symbol}")
    
    return data

@router.get("/{symbol}/info")
async def get_ticker_info(symbol: str):
    """Récupère les fondamentaux d'une valeur (PER, Market Cap, Secteur, etc.)."""
    info = await fetcher.get_ticker_info(symbol.upper())
    if info.get('source') == 'unknown':
        raise HTTPException(status_code=404, detail=f"Ticker {symbol} introuvable")
    return info
