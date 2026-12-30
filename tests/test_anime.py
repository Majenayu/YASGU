from PIL import ImageChops
import pytest
from scripts.anime_preview import frame, N


def test_animation():
    first = frame("ember", 0)
    assert first.size == (720, 1280)
    for other in (frame("ember", 24), frame("tide", 0)):
        assert ImageChops.difference(first, other).crop((0,0,720,960)).getbbox()
    assert first == frame("ember", 0)
    assert frame("ember", N//2, ["Hello","Bye"]) != frame("ember", N//2)


def test_caption_limit():
    with pytest.raises(ValueError):
        frame("ember", 0, ["W"*80, "Bye"])
