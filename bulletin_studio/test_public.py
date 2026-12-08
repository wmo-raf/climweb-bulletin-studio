from django.test import SimpleTestCase

from .public import split_header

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
