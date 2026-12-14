from datetime import datetime, timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.organizations.models import MembershipType, Organization
from shiftings.shifts.models import Shift


class ShiftDeleteViewTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        member_type = MembershipType.objects.get(organization=self.organization, default=True)
        member_type.permissions.add(Permission.objects.get(codename='delete_shifts'))
        self.member = User.objects.get(username='jd')
        self.admin = User.objects.get(username='elliot')

    def create_shift(self, days: int) -> Shift:
        start = datetime.now().replace(microsecond=0) + timedelta(days=days)
        return Shift.objects.create(
            organization=self.organization,
            name='Test shift',
            start=start,
            end=start + timedelta(hours=2),
        )

    def delete(self, user: User, shift: Shift):
        self.client.force_login(user)
        return self.client.post(reverse('shift_delete', args=[shift.pk]))

    def test_member_can_delete_future_shift(self) -> None:
        shift = self.create_shift(days=1)
        response = self.delete(self.member, shift)
        self.assertRedirects(
            response, reverse('organization', args=[self.organization.pk]), fetch_redirect_response=False
        )
        self.assertFalse(Shift.objects.filter(pk=shift.pk).exists())

    def test_member_cannot_delete_past_shift(self) -> None:
        shift = self.create_shift(days=-1)
        response = self.delete(self.member, shift)
        self.assertRedirects(response, shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(Shift.objects.filter(pk=shift.pk).exists())

    def test_member_cannot_delete_past_shift_via_http_delete(self) -> None:
        shift = self.create_shift(days=-1)
        self.client.force_login(self.member)
        self.client.delete(reverse('shift_delete', args=[shift.pk]))
        self.assertTrue(Shift.objects.filter(pk=shift.pk).exists())

    def test_admin_can_delete_past_shift(self) -> None:
        shift = self.create_shift(days=-1)
        self.delete(self.admin, shift)
        self.assertFalse(Shift.objects.filter(pk=shift.pk).exists())
