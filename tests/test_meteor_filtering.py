from app.schemas.meteor_shower import MeteorShowerEvent
from app.services.filtering import filter_meteor_shower_events
from app.services.meteor_dataset import load_meteor_dataset
from app.services.meteor_showers import generate_occurrences, to_meteor_shower_event


def events_2026():
    dataset = load_meteor_dataset()
    return [to_meteor_shower_event(o, dataset.source.edition)
            for o in generate_occurrences(dataset.showers, 2026, 2026)]


def test_no_filter_returns_everything():
    events = events_2026()
    assert filter_meteor_shower_events(events) == events


def test_min_zhr_is_inclusive_at_the_exact_limit():
    events = events_2026()
    # exista exact doua ploi cu ZHR 100 sau mai mult: Perseide (100) si Geminide (150)
    assert {e.shower_code for e in filter_meteor_shower_events(events, min_zhr=100)} == {"PER", "GEM"}
    assert {e.shower_code for e in filter_meteor_shower_events(events, min_zhr=101)} == {"GEM"}
    assert filter_meteor_shower_events(events, min_zhr=151) == []


def test_filter_does_not_modify_input():
    events = events_2026()
    filter_meteor_shower_events(events, min_zhr=150)
    assert len(events) == 9


def test_converter_fields():
    quad = next(e for e in events_2026() if e.shower_code == "QUA")
    assert isinstance(quad, MeteorShowerEvent)
    assert quad.id == "IMO-QUA-2026"
    assert quad.name == "Quadrantids 2026"
    assert quad.source == "IMO Meteor Shower Calendar"
    assert quad.event_date == quad.peak_at.date()
    assert quad.peak_solar_longitude_deg == 283.15
    assert quad.dataset_edition == "2026"
