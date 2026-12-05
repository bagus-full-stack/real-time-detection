import pytest

from core import areas, stats

V = ([0.5, 0.0], [0.5, 1.0])  # ligne verticale, de haut en bas


def test_crossing_direction_and_misses():
    a, b = V
    assert areas.crossed(a, b, (0.8, 0.5), (0.2, 0.5)) == 1    # droite -> gauche : côté négatif -> positif
    assert areas.crossed(a, b, (0.2, 0.5), (0.8, 0.5)) == -1
    assert areas.crossed(a, b, (0.2, 0.5), (0.4, 0.5)) == 0    # reste du même côté
    assert areas.crossed([0.5, 0.0], [0.5, 0.3], (0.2, 0.9), (0.8, 0.9)) == 0  # traverse la droite, pas le segment


def test_clean_areas_rejects_bad_input():
    z = {"name": " a ", "rect": [0, 0, 0.5, 0.5]}
    assert areas.clean_areas([z], [])[0][0]["name"] == "a"
    with pytest.raises(ValueError):
        areas.clean_areas([z, {**z, "name": "A"}], [])
    with pytest.raises(ValueError):
        areas.clean_areas([{"name": "", "rect": [0, 0, 1, 1]}], [])
    with pytest.raises(ValueError):
        areas.clean_areas([], [{"name": "l", "a": [0, 0], "b": [1.5, 0]}])
    with pytest.raises(ValueError):
        areas.clean_areas([z] * 6, [])


def test_stats_passages_per_day(tmp_path):
    from core.db import get_db
    db = get_db(str(tmp_path))
    for d, n in (("2026-01-01", stats.LINE_IN), ("2026-01-01", stats.LINE_IN), ("2026-01-01", stats.LINE_OUT), ("2026-01-02", stats.LINE_OUT)):
        db.add_log(d, "10:00:00", n, "porte", "x.jpg")
    assert stats.compute(db)["passages"] == [{"date": "2026-01-02", "entrees": 0, "sorties": 1},
                                             {"date": "2026-01-01", "entrees": 2, "sorties": 1}]
