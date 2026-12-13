from django.test import SimpleTestCase

from .public import split_header, summary

HEADER = ('<div class="bs-header bs-header-dark bs-header-photo" style="background-color:#175243">'
          '<img class="bs-header-image" src="/media/images/x.width-1600.jpg" alt="">'
          '<span class="bs-eyebrow">Agro · 10-day</span><h1 class="bs-header-title">Bulletin &lt;div&gt;</h1>'
          '<div class="bs-badges"><span class="bs-badge">No. 33</span></div></div>')
BODY = '<div class="bs-text"><p>Rain</p></div><figure class="bs-figure"><img src="/x.png" alt=""></figure>'


class SplitHeaderTests(SimpleTestCase):
    def test_the_header_that_opens_the_bulletin(self):
        self.assertEqual(split_header(HEADER + BODY), (HEADER, BODY))

    def test_a_header_written_on_several_lines(self):
        header = HEADER.replace("<h1", "\n<h1").replace("</h1>", "</h1>\n\n")
        self.assertEqual(split_header(header + "\n" + BODY), (header, "\n" + BODY))

    def test_a_header_alone(self):
        self.assertEqual(split_header(HEADER), (HEADER, ""))

    def test_no_header_first(self):
        for html in (BODY + HEADER, '<figure class="bs-flash-image"><img src="/f.png" alt=""></figure>',
                     "text" + HEADER, '<hr class="bs-divider">' + HEADER, "",
                     '<div class="bs-headers">x</div>' + BODY):
            self.assertEqual(split_header(html), ("", html))

    def test_an_unclosed_header_is_left_whole(self):
        self.assertEqual(split_header(HEADER[:-6]), ("", HEADER[:-6]))


class SummaryTests(SimpleTestCase):
    """The line under a bulletin's title in its product's list of items."""

    SUB = HEADER.replace('<div class="bs-badges">', '<p class="bs-header-sub">Every ten days</p><div class="bs-badges">')

    def test_what_the_bulletin_says_first(self):
        html = self.SUB + (
            '<div class="bs-text"><h2 class="bs-h2"><span>Key messages</span></h2></div>'
            '<figure class="bs-figure"><img src="/x.png" alt="Rain"><figcaption class="bs-caption">Map</figcaption></figure>'
            '<div class="bs-cols"><div class="bs-col"><div class="bs-text"><p class="bs-p"><strong>Rain</strong>'
            '<span style="white-space: pre-wrap;"> above\n normal &amp; more:</span></p><ul class="bs-ul">'
            '<li class="bs-li">in the west;<ul><li>Bobo</li></ul></li><li class="bs-li">dry<br>spells.</li></ul>'
            '</div></div></div><table><tr><td>Station</td></tr></table>')
        self.assertEqual(summary(html), "Rain above normal & more: in the west; Bobo dry spells.")

    def test_the_subtitle_when_only_figures_follow(self):
        self.assertEqual(summary(self.SUB + BODY.replace("<p>Rain</p>", "")), "Every ten days")
        self.assertIsNone(summary(HEADER + '<figure class="bs-figure"><img src="/x.png" alt=""></figure>'))
        self.assertIsNone(summary(""))

    def test_a_flash_says_its_post(self):
        html = ('<figure class="bs-flash-image"><img src="/f.gif" alt=""></figure><div class="bs-text bs-flash-caption">'
                '<p class="bs-p"><span class="bs-bold">Heavy rain</span><br>Stay home</p></div>')
        self.assertEqual(summary(html), "Heavy rain Stay home")

    def test_cut_at_160_characters_as_climweb_cuts_the_others(self):
        words = " ".join(["word"] * 100)
        text = summary(f"<p>{words}</p><p>never read</p>")
        self.assertEqual(len(text), 160)
        self.assertTrue(text.endswith("…"))
        self.assertEqual(summary("<p>short</p><p>and more</p>"), "short and more")
