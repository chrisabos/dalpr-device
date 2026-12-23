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
