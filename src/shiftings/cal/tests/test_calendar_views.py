from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.models import User


class CalendarViewsTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.client.force_login(User.objects.get(username='jd'))

    def test_month_view_skips_links_for_padding_days(self) -> None:
        # March 2026 starts on a Sunday, so Monday-Saturday of week 1 are padding cells.
        response = self.client.get(reverse('overview_month', args=[3, 2026]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(reverse('overview_day', args=['2026-03-01']), html)
        self.assertNotIn(reverse('overview_day', args=['None']), html)

    def test_day_views_return_404_for_invalid_date(self) -> None:
        for url_name in ('overview_day', 'overview_day_shift_types'):
            for bad_date in ('None', 'not-a-date', '2026-02-30'):
                with self.subTest(url_name=url_name, bad_date=bad_date):
                    response = self.client.get(reverse(url_name, args=[bad_date]))
                    self.assertEqual(response.status_code, 404)

    def test_day_views_render_valid_date(self) -> None:
        for url_name in ('overview_day', 'overview_day_shift_types'):
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name, args=['2026-03-01']))
                self.assertEqual(response.status_code, 200)
