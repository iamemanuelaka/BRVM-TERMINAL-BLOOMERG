"""Tests hors ligne : lecture du tableau brvm.org, historique du soir, routage BRVM / Yahoo."""
import asyncio
import os
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.services import data_fetcher
from app.services.data_fetcher import DataFetcher, parse_brvm_cours, is_brvm
from app.models import Base, Ticker, OHLCV
from app.tasks import save_brvm_close

# Extrait synthétique, mêmes colonnes que brvm.org/fr/cours-actions/0
HTML = """
<table><tr><th>Symbole</th><th>Nom</th><th>Volume</th><th>Cours veille (FCFA)</th>
<th>Cours Ouverture (FCFA)</th><th>Cours Clôture (FCFA)</th><th>Variation (%)</th></tr>
<tr><td>SNTS</td><td>SONATEL SENEGAL</td><td>4\xa0965</td><td>3\xa0925</td><td>3\xa0900</td><td>3\xa0845</td><td>-2,04</td></tr>
<tr><td>BICC</td><td>BICI COTE D'IVOIRE</td><td>0</td><td>28 150</td><td>0</td><td>28 150</td><td>0,00</td></tr>
<tr><td>XXXX</td><td>PAS UN TITRE BRVM</td><td>1</td><td>1</td><td>1</td><td>1</td><td>0</td></tr>
</table>"""


def test_parse_reads_columns_in_brvm_order():
    rows = {t['symbol']: t for t in parse_brvm_cours(HTML)}
    assert set(rows) == {'SNTS', 'BICC'}
    snts = rows['SNTS']
    assert (snts['price'], snts['volume'], snts['prev_close'], snts['open'], snts['change_pct']) == (3845, 4965, 3925, 3900, -2.04)
    assert snts['currency'] == 'XOF'
    assert rows['BICC']['open'] == 28150  # pas d'échange : ouverture = clôture


def test_routing_never_sends_brvm_to_yahoo():
    assert is_brvm('snts') and is_brvm('SAFC')
    assert not is_brvm('TTE.PA') and not is_brvm('AAPL')
    assert not hasattr(data_fetcher, 'YAHOO_BRVM_MAPPING')


def test_save_close_then_read_history(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Ticker.__table__, OHLCV.__table__])  # autres tables : types PostgreSQL
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(data_fetcher, 'SessionLocal', Session)

    day = datetime(2026, 12, 15, tzinfo=timezone.utc)
    tickers = parse_brvm_cours(HTML)
    db = Session()
    assert save_brvm_close(db, tickers, day) == 2
    save_brvm_close(db, tickers, day)  # relance le même soir : pas de doublon
    assert db.query(OHLCV).count() == 2
    assert db.get(Ticker, 'SNTS').currency == 'XOF'
    db.close()

    fetcher = DataFetcher()
    monkeypatch.setattr(fetcher, 'fetch_yahoo_ohlcv', lambda *a, **k: (_ for _ in ()).throw(AssertionError('Yahoo appelé pour un titre BRVM')))
    data = asyncio.run(fetcher.get_ohlcv('SNTS', days=3650))
    asyncio.run(fetcher.close())
    assert data == [{'time': '2026-12-15', 'open': 3900, 'high': 3900, 'low': 3845, 'close': 3845, 'volume': 4965}]
