from device.consensus import Consensus
from device.recognizer import PlateRead, normalize_plate


def r(t, c=0.95):
    return PlateRead(t, c)


def test_needs_min_frames_and_emits_once():
    c = Consensus(min_frames=3, min_confidence=0.8, track_timeout_s=2)
    assert c.update([r("ABC123")], 0.0) == []
    assert c.update([r("ABC123")], 0.2) == []
    out = c.update([r("ABC123")], 0.4)
    assert [x.plate for x in out] == ["ABC123"] and out[0].frames == 3
    assert c.update([r("ABC123")], 0.6) == []  # same pass, no second emit


def test_low_confidence_never_confirms():
    c = Consensus(3, 0.8, 2)
    for i in range(10):
        assert c.update([r("ABC123", 0.5)], i * 0.2) == []


def test_ocr_noise_does_not_confirm():
    c = Consensus(3, 0.8, 2)
    seen = []
    for i, t in enumerate(["ABC123", "A8C123", "ABC12", "ABC123"]):
        seen += c.update([r(t)], i * 0.2)
    assert seen == []


def test_track_times_out_and_new_pass_reemits():
    c = Consensus(2, 0.8, 1.0)
    c.update([r("XYZ9")], 0.0)
    assert len(c.update([r("XYZ9")], 0.1)) == 1
    assert c.update([], 5.0) == []
    c.update([r("XYZ9")], 5.1)
    assert len(c.update([r("XYZ9")], 5.2)) == 1  # store-level dedupe handles repeats


def test_two_reads_same_frame_count_once():
    c = Consensus(2, 0.8, 1)
    assert c.update([r("AAA1"), r("AAA1")], 0) == []


def test_normalize_matches_backend():
    assert normalize_plate("abc-123") == "ABC123"
    assert normalize_plate("O0I1") == "O0I1"  # no folding of look-alikes
    assert normalize_plate("!") is None and normalize_plate("ABCDEFGHI") is None


def test_default_confirms_on_one_frame_once_per_pass():
    c = Consensus()
    assert c.min_frames == 1 and c.min_conf == 0.7
    out = c.update([r("ABC123")], 0.0)
    assert [x.plate for x in out] == ["ABC123"] and out[0].frames == 1
    assert c.update([r("ABC123")], 0.2) == []  # same pass, no second emit


def test_default_single_frame_still_needs_confidence():
    c = Consensus()
    assert c.update([r("ABC123", 0.6)], 0.0) == []
    # a later, better frame in the same pass confirms (mean of all reads in the pass)
    assert c.update([r("ABC123", 0.95)], 0.2)[0].frames == 2  # mean 0.775


def test_config_default_is_one_frame():
    from device.config import Config
    assert Config().min_frames == 1 and Config().min_confidence == 0.7


# --- voting across the frames of one car ---

def at(t, c, x=100, w=100):
    return PlateRead(t, c, (x, 200, x + w, 200 + w // 2))


def voting(**kw):
    return Consensus(vote_frames=3, vote_wait_s=1.0, **kw)


def test_vote_saves_only_the_winning_text():
    c = voting()
    assert c.update([at("ABC1Z34", 0.7)], 0.0) == []
    assert c.update([at("ABC1234", 0.9, 140)], 0.2) == []
    out = c.update([at("ABC1234", 0.8, 180)], 0.4)
    assert [(x.plate, x.frames, x.confidence) for x in out] == [("ABC1234", 2, 0.85)]
    assert c.update([at("ABC1Z34", 0.7, 220)], 0.6) == [] and c.flush() == []  # the slip is never saved


def test_one_frame_plate_counts_after_the_wait():
    c = voting()
    assert c.update([at("ABC1234", 0.9)], 0.0) == []
    assert c.update([], 0.5) == []
    assert [x.plate for x in c.update([], 1.0)] == ["ABC1234"]
    assert c.update([], 9.0) == []


def test_one_frame_plate_survives_a_gap_in_processing_and_the_end_of_a_run():
    c = voting()
    c.update([at("ABC1234", 0.9)], 0.0)
    assert [x.plate for x in c.update([], 60.0)] == ["ABC1234"]
    c.update([at("XYZ9876", 0.9)], 61.0)
    assert [x.plate for x in c.flush()] == ["XYZ9876"] and c.flush() == []


def test_similar_plates_in_one_frame_are_two_cars():
    c = voting()
    out = []
    for i in range(3):
        out += c.update([at("ABC1234", 0.9, 100), at("ABC1235", 0.9, 250)], i * 0.2)
    assert sorted(x.plate for x in out) == ["ABC1234", "ABC1235"]


def test_different_or_distant_plates_do_not_share_a_vote():
    for other in (at("XYZ9876", 0.9, 120), at("ABC1235", 0.9, 900), at("ABC1235", 0.9, 100, w=300)):
        c = voting()
        c.update([at("ABC1234", 0.9)], 0.0)
        c.update([other], 0.2)
        assert sorted(x.plate for x in c.flush()) == ["ABC1234", other.text]


def test_later_frames_can_overturn_a_confirmed_text():
    c = Consensus()  # vote_frames=1: confirms at once
    assert [x.plate for x in c.update([at("ABC1Z34", 0.75)], 0.0)] == ["ABC1Z34"]
    assert [x.plate for x in c.update([at("ABC1234", 0.9)], 0.2)] == ["ABC1234"]


def test_confirmed_read_carries_context_of_its_best_frame():
    c = voting()
    c.update([at("ABC1234", 0.7)], 0.0, context="a")
    c.update([at("ABC1234", 0.9)], 0.2, context="b")
    [out] = c.update([at("ABC1234", 0.8)], 0.4, context="c")
    assert out.context == "b"
