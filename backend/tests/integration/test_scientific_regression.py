"""Live scientific regression tests (excluded from fast offline suite; run with -m slow)."""

from datetime import date

import pytest

from app.core.coastline import CoastlineCorridorBuilder
from app.core.satellite import SatelliteIngestor
from app.schemas.prediction import DateRange


@pytest.mark.slow
def test_july_2026_event_detects_sargassum() -> None:
    builder = CoastlineCorridorBuilder()
    corridor = builder.build_corridor((18.468, -68.395), (18.504, -68.375), forecast_hours=72)
    ingestor = SatelliteIngestor()
    result = ingestor.detect_sargassum(
        aoi_bbox=corridor.aoi_bbox_wgs84,
        date_range=DateRange(start_date=date(2026, 7, 17), end_date=date(2026, 7, 19)),
    )
    assert len(result.tiles_used) > 0
    assert len(result.balsas) > 0


@pytest.mark.slow
def test_december_2026_clean_day_has_zero_false_positives() -> None:
    builder = CoastlineCorridorBuilder()
    corridor = builder.build_corridor((18.468, -68.395), (18.504, -68.375), forecast_hours=72)
    ingestor = SatelliteIngestor()
    result = ingestor.detect_sargassum(
        aoi_bbox=corridor.aoi_bbox_wgs84,
        date_range=DateRange(start_date=date(2026, 12, 24), end_date=date(2026, 12, 26)),
    )
    assert len(result.balsas) == 0
