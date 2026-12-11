from django.test import SimpleTestCase

from shiftings.utils.fields.html_color import calc_text_color


class HtmlColorTest(SimpleTestCase):
    def test_valid_colors_return_contrasting_text_color(self) -> None:
        self.assertEqual(calc_text_color('#000000'), '#fff')
        self.assertEqual(calc_text_color('#ffffff'), '#000')
        self.assertEqual(calc_text_color('#FD7E14'), '#000')

    def test_missing_hash_with_length_7_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            calc_text_color('1234567')

    def test_invalid_length_with_hash_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            calc_text_color('#fff')
        with self.assertRaises(ValueError):
            calc_text_color('#12345678')

    def test_missing_hash_and_invalid_length_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            calc_text_color('red')
