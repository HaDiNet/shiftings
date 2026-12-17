from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.forms.user_form import UserCreateForm, UserUpdateForm
from shiftings.accounts.models import BaseUser, User
from shiftings.events.models import Event
from shiftings.organizations.models import Organization, OrganizationDummyUser
from shiftings.shifts.models import Participant, Shift


class UserCreateFormTest(TestCase):
    def _build_payload(self, **overrides: str) -> dict[str, str]:
        payload = {
            'username': 'form-user',
            'display_name': 'Form User',
            'first_name': 'Form',
            'last_name': 'User',
            'email': 'form-user@example.com',
            'phone_number': '',
            'password': 'S3cure!Passw0rd',
            'confirm_password': 'S3cure!Passw0rd',
        }
        payload.update(overrides)
        return payload

    def test_valid_passwords_validate(self) -> None:
        form = UserCreateForm(data=self._build_payload())

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['username'], 'form-user')

    def test_mismatched_passwords_add_errors_to_both_fields(self) -> None:
        form = UserCreateForm(data=self._build_payload(confirm_password='Different!Passw0rd'))

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['password'], ['Please enter matching passwords'])
        self.assertEqual(form.errors['confirm_password'], ['Please enter matching passwords'])

    def test_common_password_is_rejected(self) -> None:
        form = UserCreateForm(data=self._build_payload(password='12345678', confirm_password='12345678'))

        self.assertFalse(form.is_valid())
        self.assertIn('password', form.errors)


class UserUpdateFormTest(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username='update-user',
            password='secret',
            first_name='First',
            last_name='Last',
            email='update@example.com',
        )

    def test_non_ldap_user_has_required_identity_fields(self) -> None:
        form = UserUpdateForm(instance=self.user)

        self.assertTrue(form.fields['first_name'].required)
        self.assertTrue(form.fields['last_name'].required)
        self.assertTrue(form.fields['email'].required)

    def test_ldap_user_disables_identity_fields_and_preserves_values(self) -> None:
        self.user.ldap_user = object()

        form = UserUpdateForm(
            instance=self.user,
            data={
                'first_name': 'Changed',
                'last_name': 'Changed',
                'email': 'changed@example.com',
                'display_name': 'Display',
                'phone_number': '',
            },
        )

        self.assertTrue(form.fields['first_name'].disabled)
        self.assertTrue(form.fields['last_name'].disabled)
        self.assertTrue(form.fields['email'].disabled)
        self.assertTrue(form.is_valid())

    def test_ldap_user_clean_raises_when_identity_cleaned_data_differs(self) -> None:
        self.user.ldap_user = object()
        form = UserUpdateForm(
            instance=self.user,
            data={
                'first_name': 'First',
                'last_name': 'Last',
                'email': 'update@example.com',
                'display_name': 'Display',
                'phone_number': '',
            },
        )
        self.assertTrue(form.is_valid())
        form.cleaned_data['email'] = 'tampered@example.com'

        with self.assertRaises(ValidationError):
            form.clean()


class UserModelTest(TestCase):
    fixtures = ['user', 'organization']

    def test_display_and_base_user_str(self) -> None:
        bob = User.objects.get(username='bob')
        elliot = User.objects.get(username='elliot')
        base_only = BaseUser.objects.create(username='base-only', first_name='Base', last_name='User')

        self.assertEqual(str(bob), 'Bob')
        self.assertEqual(elliot.display, 'Elliot Reid')
        self.assertEqual(str(bob.baseuser_ptr), 'Bob')
        self.assertEqual(str(base_only), 'Base User')
        self.assertEqual(bob.get_absolute_url(), reverse('user_profile'))

    def test_organizations_events_and_shift_count_with_claimed_dummy(self) -> None:
        org = Organization.objects.get(pk=1)
        member = User.objects.get(username='jd')
        group_member = User.objects.get(username='gooch')
        outsider = User.objects.get(username='jordan')
        event = Event.objects.create(
            organization=org,
            name='Annual Gala',
            start_date=datetime.now().date(),
            end_date=(datetime.now() + timedelta(days=1)).date(),
        )

        self.assertEqual(list(member.organizations), [org])
        self.assertEqual(list(group_member.organizations), [org])
        self.assertEqual(list(outsider.organizations), [])
        self.assertEqual(list(member.events), [event])

        dummy = OrganizationDummyUser.objects.create(
            username='claimed-dummy',
            first_name='Dummy',
            organization=org,
            claimed_by=member,
        )
        shift_one = Shift.objects.create(
            organization=org,
            name='Direct shift',
            start=datetime(2099, 1, 1, 10, 0),
            end=datetime(2099, 1, 1, 12, 0),
        )
        shift_two = Shift.objects.create(
            organization=org,
            name='Dummy shift',
            start=datetime(2099, 1, 2, 10, 0),
            end=datetime(2099, 1, 2, 12, 0),
        )
        shift_one.participants.add(Participant.objects.create(user=member))
        shift_two.participants.add(Participant.objects.create(user=dummy))

        self.assertEqual(member.shift_count, 2)
