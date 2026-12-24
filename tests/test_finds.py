from device.finds import Finds


def box(x, y=500, w=100):
    return (x, y, x + w, y + w // 2)


def run(frames, dt=0.3):
    f = Finds()
    for i, boxes in enumerate(frames):
        f.update(boxes, i * dt)
    return f


def test_a_plate_that_is_never_read_is_one_find():
    f = run([[(box(500 + 20 * i, w=100 + 3 * i), None)] for i in range(10)])
    assert (f.found, f.read) == (1, 0)


def test_two_plates_side_by_side_are_two_finds():
    f = run([[(box(500), None), (box(1100), None)]] * 5)
    assert f.found == 2


def test_a_read_plate_is_followed_by_its_text_even_far_away():
    f = run([[(box(500), "ABC1234")], [(box(3000), "ABC1284")], [(box(3010), None)]])
    assert f.found == 1


def test_different_texts_are_different_cars_even_in_the_same_place():
    assert run([[(box(500), "ABC1234")], [(box(500), "XYZ9876")]]).found == 2


def test_saved_counts_a_car_once():
    f = run([[(box(500), "ABC1234"), (box(1500), None)]])
    f.saved("ABC1234")
    f.saved("ABC1234")
    f.saved("NOTSEEN")
    assert (f.found, f.read) == (2, 1)


def test_gone_for_a_while_or_after_a_reset_it_is_a_new_find():
    f = run([[(box(500), None)], [], [(box(500), None)]], dt=1.5)
    assert f.found == 2
    f.reset()
    f.update([(box(500), None)], 3.1)
    assert f.found == 3


def test_steps_say_how_far_each_plate_got_and_how_it_looked():
    f = Finds()
    f.update([(box(500, w=60), None), (box(1500), "XYZ9876"), (box(2500), "ABC1234")], 0.0,
             {box(500, w=60): "blurred", box(1500): "clear", box(2500): "clear"})
    f.update([(box(505, w=90), None)], 0.3, {box(505, w=90): "dark"})   # judged where it is largest
    f.update([(box(510, w=70), None)], 0.6, {box(510, w=70): "clear"})
    assert f.saved("ABC1234") == "clear" and f.saved("NOTSEEN") is None
    assert not f.steps                                                    # still in view
    f.reset()
    assert f.steps == {"dark.unread": 1, "clear.unsure": 1, "clear.read": 1}
    assert f.totals() == {"found": 3, "read": 1, **f.steps}


def test_a_plate_voted_on_until_after_it_left_still_counts_as_read():
    f = Finds()
    f.update([(box(500), "ABC1234")], 0.0, {box(500): "clear"})
    f.update([], 2.5)                       # out of view: voting ends in this same frame
    f.saved("ABC1234")
    f.update([], 2.8)
    assert f.read == 1 and f.steps == {"clear.read": 1}
