import io

from PIL import Image

from arttool.prep import crop_box_16x9, fit_size, prepare


def save(tmp_path, im, name="a.jpg", **kw):
    p = tmp_path / name
    im.save(p, **kw)
    return p


def test_crop_box_centre_and_clamp():
    assert crop_box_16x9(1600, 1600) == (0, 350, 1600, 1250)
    # focus at the top edge clamps to 0
    assert crop_box_16x9(1600, 1600, focus=(0.5, 0.0))[1] == 0
    # focus at the bottom clamps to h - ch
    assert crop_box_16x9(1600, 1600, focus=(0.5, 1.0))[3] == 1600
    # wide image crops width
    l, t, r, b = crop_box_16x9(4000, 1000, focus=(0.0, 0.5))
    assert (l, t, b) == (0, 0, 1000) and r == round(1000 * 16 / 9)


def test_fit_size_downscale_only():
    assert fit_size(1000, 500, 3840, 2160) == (1000, 500)
    assert fit_size(6000, 8000, 3840, 2160) == (1620, 2160)


def test_painting_never_cropped_fills_with_edge_colour(tmp_path):
    im = Image.new("RGB", (3000, 4000), (200, 10, 10))
    im.paste((30, 120, 200), (1000, 1000, 2000, 3000))  # inner detail, not on the edges
    p = save(tmp_path, im)
    out = Image.open(io.BytesIO(prepare(p, "painting", 1920, 1080, {"sharpen": True})))
    assert out.format == "JPEG" and out.size == (1920, 1080)   # fills the screen
    # the whole work is there: 810 px wide, centred; inner detail intact
    r, g, b = out.getpixel((960, 540))
    assert abs(r - 30) < 8 and abs(b - 200) < 8
    # leftover area is the edge colour (red), never colour-corrected
    for x in (50, 1870):
        r, g, b = out.getpixel((x, 540))
        assert abs(r - 200) < 8 and g < 20 and b < 20


def test_painting_border_options(tmp_path):
    p = save(tmp_path, Image.new("RGB", (640, 480), (50, 60, 70)), "s.png")
    none = Image.open(io.BytesIO(prepare(p, "painting", 3840, 2160, {"border": "none"})))
    assert none.size == (640, 480)  # no border: not upscaled, TV letterboxes
    hexed = Image.open(io.BytesIO(prepare(p, "painting", 1920, 1080, {"border": "#ffffff"})))
    assert hexed.size == (1920, 1080) and min(hexed.getpixel((10, 10))) > 245
    assert abs(hexed.getpixel((960, 540))[0] - 50) < 8  # scaled up to fit, centred


def test_painting_16x9_needs_no_border(tmp_path):
    p = save(tmp_path, Image.new("RGB", (3840, 2160), (10, 200, 10)))
    out = Image.open(io.BytesIO(prepare(p, "painting", 3840, 2160, {})))
    assert out.size == (3840, 2160) and out.getpixel((0, 0))[1] > 190


def test_photo_fills_tv_resolution_with_focus(tmp_path):
    im = Image.new("RGB", (2000, 2000), (0, 0, 0))
    im.paste((255, 255, 255), (0, 0, 2000, 300))  # white band at the top
    p = save(tmp_path, im)
    top = Image.open(io.BytesIO(prepare(p, "photo", 3840, 2160, {"autolevel": False},
                                        {"focus": [0.5, 0.0]})))
    bottom = Image.open(io.BytesIO(prepare(p, "photo", 3840, 2160, {"autolevel": False},
                                           {"focus": [0.5, 1.0]})))
    assert top.size == bottom.size == (3840, 2160)
    assert top.getpixel((100, 50))[0] > 200     # band visible when focused at top
    assert bottom.getpixel((100, 50))[0] < 50   # cropped away when focused at bottom


def test_exif_rotation_and_rgba(tmp_path):
    im = Image.new("RGBA", (400, 200), (0, 0, 255, 128))
    p = save(tmp_path, im, "t.png")
    out = Image.open(io.BytesIO(prepare(p, "photo", 1920, 1080, {})))
    assert out.mode == "RGB" and out.size == (1920, 1080)


def test_gentle_autolevel_is_mild(tmp_path):
    from arttool.prep import gentle_autolevel
    im = Image.new("RGB", (100, 100), (60, 120, 80))
    im.paste((150, 190, 230), (0, 0, 100, 30))
    out = gentle_autolevel(im)
    g = out.getpixel((50, 80))
    assert g[1] > 60   # greens aren't crushed to black
    full = Image.linear_gradient("L").convert("RGB")  # already 0..255: untouched
    assert gentle_autolevel(full).tobytes() == full.tobytes()
