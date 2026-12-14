"""The live change signal behind the page's instant refresh."""

import core.live as live


def test_publish_wakes_a_reader_with_the_changed_views():
    start = live.revision()
    live.publish("usage")
    revision, topics = live.wait_since(start, timeout=0)
    assert revision == start + 1
    assert topics == ("usage",)


def test_only_known_view_names_are_published():
    start = live.revision()
    # An unknown name is dropped, so a caller cannot send arbitrary text to
    # every open page.
    live.publish("api-key=secret")
    live.publish("")
    assert live.revision() == start


def test_a_wait_without_a_change_keeps_the_revision():
    current = live.revision()
    revision, topics = live.wait_since(current, timeout=0.01)
    assert revision == current
    assert topics == ()


def test_one_reader_does_not_consume_another_readers_topics():
    start = live.revision()
    live.publish("schedule")
    assert live.wait_since(start, timeout=0)[1] == ("schedule",)
    # A second page that reads the same window still learns what changed.
    assert live.wait_since(start, timeout=0)[1] == ("schedule",)
