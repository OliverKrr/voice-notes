from voice_notes import pages


def test_a_page_has_a_menu_of_its_sections() -> None:
    body = pages.with_side(
        '<h2>One <span class="k">7 days</span></h2><h2 id="b">Two</h2><h2>Three</h2>'
    )
    assert '<a href="#s1">One</a><a href="#b">Two</a><a href="#s3">Three</a></nav>' in body
    assert '<h2 id="s1">' in body and '<h2 id="b">' in body and '<h2 id="s3">' in body
    assert "<nav" not in pages.with_side("<h2>Only one</h2>")
