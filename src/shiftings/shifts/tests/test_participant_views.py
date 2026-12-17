from datetime import datetime, timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.organizations.models import Organization
from shiftings.shifts.forms.participant import AddOtherParticipantForm, AddSelfParticipantForm
from shiftings.shifts.models import Participant, Shift, ShiftType


class ParticipantFormsTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.shift = Shift.objects.create(
            organization=self.organization,
            shift_type=ShiftType.objects.filter(organization=self.organization).first(),
            name='Form Participant Shift',
            place='K1 Bar',
            start=datetime(2099, 1, 1, 10, 0),
            end=datetime(2099, 1, 1, 12, 0),
            required_users=1,
            max_users=2,
        )
        self.member = User.objects.get(username='jd')
        self.other = User.objects.get(username='bob')

    def test_add_self_form_rejects_duplicate_participant(self) -> None:
        self.shift.participants.add(Participant.objects.create(user=self.member))
        form = AddSelfParticipantForm(
            self.shift,
            data={'user': self.member.pk, 'display_name': ''},
            initial={'user': self.member},
        )
        self.assertFalse(form.is_valid())
        self.assertIn('__all__', form.errors)

    def test_add_other_form_validation_branches(self) -> None:
        valid_org = AddOtherParticipantForm(
            self.shift,
            data={'org_user': self.member.pk, 'other_user': '', 'display_name': ''},
        )
        self.assertTrue(valid_org.is_valid())
        self.assertEqual(valid_org.cleaned_data['user'], self.member)

        valid_other = AddOtherParticipantForm(
            self.shift,
            data={'org_user': '', 'other_user': self.other.username, 'display_name': ''},
        )
        self.assertTrue(valid_other.is_valid())
        self.assertEqual(valid_other.cleaned_data['user'], self.other)

        unknown_user = AddOtherParticipantForm(
            self.shift,
            data={'org_user': '', 'other_user': 'no-such-user', 'display_name': ''},
        )
        self.assertFalse(unknown_user.is_valid())
        self.assertIn('other_user', unknown_user.errors)

        both_set = AddOtherParticipantForm(
            self.shift,
            data={'org_user': self.member.pk, 'other_user': self.other.username, 'display_name': ''},
        )
        self.assertFalse(both_set.is_valid())
        self.assertIn('org_user', both_set.errors)
        self.assertIn('other_user', both_set.errors)

        neither_set = AddOtherParticipantForm(
            self.shift,
            data={'org_user': '', 'other_user': '', 'display_name': ''},
        )
        self.assertFalse(neither_set.is_valid())
        self.assertIn('org_user', neither_set.errors)

        self.shift.participants.add(Participant.objects.create(user=self.member))
        duplicate_member = AddOtherParticipantForm(
            self.shift,
            data={'org_user': self.member.pk, 'other_user': '', 'display_name': ''},
        )
        self.assertFalse(duplicate_member.is_valid())
        self.assertIn('org_user', duplicate_member.errors)


class ParticipantViewsE2ETest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        now = datetime.now().replace(microsecond=0)
        self.future_shift = Shift.objects.create(
            organization=self.organization,
            name='Future Participant Shift',
            start=now + timedelta(days=2),
            end=now + timedelta(days=2, hours=2),
            required_users=1,
            max_users=4,
        )
        self.past_shift = Shift.objects.create(
            organization=self.organization,
            name='Past Participant Shift',
            start=now - timedelta(days=2),
            end=now - timedelta(days=2) + timedelta(hours=2),
            required_users=1,
            max_users=4,
        )
        self.org_admin = User.objects.get(username='elliot')
        self.member = User.objects.get(username='jd')
        self.helper = User.objects.get(username='carla')
        self.outsider = User.objects.get(username='jordan')

    def test_add_self_future_past_and_unsafe_redirect(self) -> None:
        self.client.force_login(self.helper)
        join_resp = self.client.post(
            reverse('add_participant_self', args=[self.future_shift.pk]),
            {'user': self.helper.pk, 'display_name': 'Carla Display'},
        )
        self.assertRedirects(join_resp, self.future_shift.get_absolute_url(), fetch_redirect_response=False)
        participant = self.future_shift.participants.get(user=self.helper)
        self.assertEqual(str(participant), 'Carla Display (Future Participant Shift)')
        self.assertEqual(participant.get_absolute_url(), self.future_shift.get_absolute_url())

        # Unsafe external success_url is refused with 403.
        self.client.force_login(self.member)
        evil_resp = self.client.post(
            reverse('add_participant_self', args=[self.future_shift.pk]),
            {'user': self.member.pk, 'display_name': '', 'success_url': 'https://evil.example/'},
        )
        self.assertEqual(evil_resp.status_code, 403)

        # Past shift requires add_to_past_shift.
        self.client.force_login(self.helper)
        past_url = reverse('add_participant_self', args=[self.past_shift.pk])
        self.assertEqual(
            self.client.post(past_url, {'user': self.helper.pk, 'display_name': ''}).status_code,
            403,
        )

        helper_type = self.helper.memberships.get(organization=self.organization).type
        helper_type.permissions.add(Permission.objects.get(codename='add_to_past_shift'))
        past_ok = self.client.post(past_url, {'user': self.helper.pk, 'display_name': ''})
        self.assertRedirects(past_ok, self.past_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(self.past_shift.is_participant(self.helper))

    def test_add_other_enforces_non_member_and_past_shift_permissions(self) -> None:
        future_url = reverse('add_participant_other', args=[self.future_shift.pk])
        past_url = reverse('add_participant_other', args=[self.past_shift.pk])

        # Helper (carla) has add_members_to_shifts only: can add org member, 403 on outsider.
        self.client.force_login(self.helper)
        add_member = self.client.post(future_url, {'org_user': self.member.pk, 'other_user': '', 'display_name': ''})
        self.assertRedirects(add_member, self.future_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(self.future_shift.is_participant(self.member))

        add_outsider_denied = self.client.post(
            future_url,
            {'org_user': '', 'other_user': self.outsider.username, 'display_name': ''},
        )
        self.assertEqual(add_outsider_denied.status_code, 403)
        self.assertFalse(self.future_shift.is_participant(self.outsider))

        # Member (jd) has add_non_members_to_shifts: can add outsider on future shift.
        self.client.force_login(self.member)
        add_outsider_ok = self.client.post(
            future_url,
            {'org_user': '', 'other_user': self.outsider.username, 'display_name': ''},
        )
        self.assertRedirects(add_outsider_ok, self.future_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(self.future_shift.is_participant(self.outsider))

        # Past shift GET includes warning; POST without add_to_past_shift returns 403.
        past_get = self.client.get(past_url)
        self.assertEqual(past_get.status_code, 200)
        self.assertTrue(past_get.context['form'].non_field_errors())
        self.assertEqual(
            self.client.post(past_url, {'org_user': self.helper.pk, 'other_user': '', 'display_name': ''}).status_code,
            403,
        )

        # Grant add_to_past_shift to default Member type and retry.
        self.organization.default_membership_type.permissions.add(Permission.objects.get(codename='add_to_past_shift'))
        past_ok = self.client.post(past_url, {'org_user': self.helper.pk, 'other_user': '', 'display_name': ''})
        self.assertRedirects(past_ok, self.past_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(self.past_shift.is_participant(self.helper))

    def test_remove_participant_permissions_for_self_other_and_past_shifts(self) -> None:
        future_member = Participant.objects.create(user=self.member)
        future_helper = Participant.objects.create(user=self.helper)
        self.future_shift.participants.add(future_member, future_helper)
        past_helper = Participant.objects.create(user=self.helper)
        self.past_shift.participants.add(past_helper)

        # Helper cannot remove someone else (no remove_others_from_shifts), but can remove self.
        self.client.force_login(self.helper)
        self.assertEqual(
            self.client.post(reverse('remove_participant', args=[self.future_shift.pk, future_member.pk])).status_code,
            403,
        )
        self_remove = self.client.post(
            reverse('remove_participant', args=[self.future_shift.pk, future_helper.pk]),
            {'success_url': reverse('user_profile')},
        )
        self.assertRedirects(self_remove, reverse('user_profile'), fetch_redirect_response=False)
        self.assertFalse(Participant.objects.filter(pk=future_helper.pk).exists())

        # Member with remove_others_from_shifts can remove another on future shift, but not on past shift.
        other_future = Participant.objects.create(user=self.helper)
        self.future_shift.participants.add(other_future)
        self.client.force_login(self.member)
        remove_other = self.client.post(reverse('remove_participant', args=[self.future_shift.pk, other_future.pk]))
        self.assertRedirects(remove_other, self.future_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Participant.objects.filter(pk=other_future.pk).exists())

        self.assertEqual(
            self.client.post(reverse('remove_participant', args=[self.past_shift.pk, past_helper.pk])).status_code,
            403,
        )

        # Org admin can remove participants from past shifts.
        self.client.force_login(self.org_admin)
        admin_remove = self.client.post(reverse('remove_participant', args=[self.past_shift.pk, past_helper.pk]))
        self.assertRedirects(admin_remove, self.past_shift.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(Participant.objects.filter(pk=past_helper.pk).exists())
