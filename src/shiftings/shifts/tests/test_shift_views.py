from datetime import date, datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.events.models import Event
from shiftings.organizations.models import Organization
from shiftings.shifts.forms.shift import SelectOrgForm, ShiftForm
from shiftings.shifts.models import (
    Participant,
    ParticipationPermission,
    ParticipationPermissionType,
    Shift,
    ShiftTemplateGroup,
    ShiftType,
)
from shiftings.shifts.utils.filter_mixin import ShiftFilterMixin


class DummyFilterView(ShiftFilterMixin):
    def __init__(self, request) -> None:
        self.request = request


class ShiftModelAndFormTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.other_org = Organization.objects.create(name='Other Shift Org')
        self.shift_type = ShiftType.objects.filter(organization=self.organization).first()
        self.user = User.objects.get(username='jd')

    def _shift_payload(self, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {
            'name': 'Evening Bar',
            'place': 'K1 Bar',
            'organization': self.organization.pk,
            'event': '',
            'shift_type': self.shift_type.pk,
            'start': '2099-05-01 18:00:00',
            'end': '2099-05-01 22:00:00',
            'required_users': 1,
            'max_users': 2,
            'additional_infos': '',
            'locked': False,
        }
        payload.update(overrides)
        return payload

    def test_shift_model_properties_and_clean(self) -> None:
        other_event = Event.objects.create(
            organization=self.other_org,
            name='Foreign Event',
            start_date=date(2099, 5, 1),
            end_date=date(2099, 5, 2),
        )
        mismatched = Shift(
            organization=self.organization,
            event=other_event,
            name='Mismatched',
            start=datetime(2099, 5, 1, 10, 0),
            end=datetime(2099, 5, 1, 12, 0),
        )
        with self.assertRaises(ValidationError):
            mismatched.clean()

        own_event = Event.objects.create(
            organization=self.organization,
            name='Own Event',
            email='event@example.com',
            start_date=date(2099, 5, 1),
            end_date=date(2099, 5, 2),
        )
        shift = Shift.objects.create(
            organization=self.organization,
            event=own_event,
            name='Night Shift',
            start=datetime(2099, 5, 1, 22, 0),
            end=datetime(2099, 5, 2, 2, 0),
            required_users=1,
            max_users=2,
        )
        self.assertEqual(shift.display, 'Night Shift')
        self.assertIn('2099-05-01 22:00', shift.detailed_display)
        self.assertIn('2099-05-02', shift.time_display)
        self.assertEqual(shift.email, 'event@example.com')
        self.assertFalse(shift.is_full)
        self.assertFalse(shift.has_required)
        self.assertEqual(shift.participants_missing, 2)
        self.assertEqual(shift.required_participants_missing, 1)
        self.assertIsNone(shift.confirmed_participants)

        self.organization.confirm_participation_active = True
        self.organization.save()
        shift.participants.add(Participant.objects.create(user=self.user, confirmed=True))
        shift.participants.add(Participant.objects.create(user=User.objects.get(username='carla'), confirmed=False))
        shift.participants.add(Participant.objects.create(user=User.objects.get(username='turk'), confirmed=False))
        shift = Shift.objects.get(pk=shift.pk)

        self.assertTrue(shift.is_full)
        self.assertTrue(shift.has_required)
        self.assertEqual(shift.participants_missing, 0)
        self.assertEqual(shift.required_participants_missing, 0)
        self.assertEqual(shift.confirmed_participants, 1)
        self.assertEqual(len(shift.get_slots_display()), 3)

    def test_shift_form_validation_and_system_type_filtering(self) -> None:
        system_type = ShiftType.objects.create(organization=self.organization, name='System', color='#000080')

        valid_form = ShiftForm(
            instance=Shift(organization=self.organization, shift_type=self.shift_type),
            data=self._shift_payload(),
        )
        self.assertTrue(valid_form.is_valid())
        self.assertNotIn(system_type, list(valid_form.fields['shift_type'].queryset))

        system_form = ShiftForm(
            instance=Shift(organization=self.organization, shift_type=system_type),
            data=self._shift_payload(shift_type=system_type.pk),
        )
        self.assertIn(system_type, list(system_form.fields['shift_type'].queryset))

        reversed_form = ShiftForm(
            instance=Shift(organization=self.organization, shift_type=self.shift_type),
            data=self._shift_payload(start='2099-05-01 14:00:00', end='2099-05-01 10:00:00'),
        )
        self.assertFalse(reversed_form.is_valid())
        self.assertIn('__all__', reversed_form.errors)

        too_long_end = (
            datetime(2099, 5, 1, 10, 0) + timedelta(minutes=settings.MAX_SHIFT_LENGTH_MINUTES + 1)
        ).strftime('%Y-%m-%d %H:%M:%S')
        too_long_form = ShiftForm(
            instance=Shift(organization=self.organization, shift_type=self.shift_type),
            data=self._shift_payload(start='2099-05-01 10:00:00', end=too_long_end),
        )
        self.assertFalse(too_long_form.is_valid())
        self.assertIn('end', too_long_form.errors)

    def test_shift_filter_mixin_builds_expected_queries(self) -> None:
        event = Event.objects.create(
            organization=self.organization,
            name='Filter Event',
            start_date=date(2099, 5, 1),
            end_date=date(2099, 5, 5),
        )
        matching = Shift.objects.create(
            organization=self.organization,
            event=event,
            name='Matching Shift',
            start=datetime(2099, 5, 2, 10, 0),
            end=datetime(2099, 5, 2, 12, 0),
        )
        matching.participants.add(Participant.objects.create(user=self.user))
        other_shift = Shift.objects.create(
            organization=self.other_org,
            name='Excluded Shift',
            start=datetime(2099, 5, 3, 20, 0),
            end=datetime(2099, 5, 3, 22, 0),
        )

        factory = RequestFactory()
        cases = [
            {
                'own_shifts_checkbox': 'on',
                'select_org_field': str(self.organization.pk),
                'select_event_field': str(event.pk),
                'start_after_field': '2099-05-02',
                'start_after_time_field': '09:00',
                'end_before_field': '2099-05-02',
                'end_before_time_field': '13:00',
            },
            {'start_after_field': '2099-05-02', 'end_before_field': '2099-05-02'},
            {'start_after_time_field': '09:00', 'end_before_time_field': '13:00'},
        ]
        for query in cases:
            with self.subTest(query=query):
                req = factory.get('/', query)
                req.user = self.user
                filtered = list(Shift.objects.filter(DummyFilterView(req).get_filters()))
                self.assertIn(matching, filtered)
                self.assertNotIn(other_shift, filtered)

        invalid_req = factory.get('/', {'start_after_field': 'not-a-date'})
        invalid_req.user = self.user
        self.assertEqual(Shift.objects.filter(DummyFilterView(invalid_req).get_filters()).count(), 2)


class ShiftViewsIntegrationTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.shift_type = ShiftType.objects.filter(organization=self.organization).first()
        self.member = User.objects.get(username='jd')
        self.outsider = User.objects.get(username='jordan')
        self.global_admin = User.objects.get(username='perry')

    def test_select_org_view_limits_choices_and_redirects(self) -> None:
        form = SelectOrgForm(user=self.member)
        self.assertEqual(list(form.fields['organization'].queryset), [self.organization])

        self.client.force_login(self.member)
        response = self.client.post(
            reverse('shift_org_select'),
            {'organization': self.organization.pk, 'action_date': '2099-06-10'},
        )
        self.assertRedirects(
            response,
            f"{reverse('shift_create', args=[self.organization.pk])}?date=2099-06-10",
            fetch_redirect_response=False,
        )

    def test_shift_create_update_and_system_shift_type_guard(self) -> None:
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.get(reverse('shift_create', args=[self.organization.pk])).status_code,
            403,
        )

        self.client.force_login(self.member)
        create_get = self.client.get(reverse('shift_create', args=[self.organization.pk]), {'date': '2099-06-10'})
        self.assertEqual(create_get.status_code, 200)
        self.assertIn('org_template_form', create_get.context)

        create_post = self.client.post(
            reverse('shift_create', args=[self.organization.pk]),
            {
                'name': 'Created Shift',
                'place': 'K1 Bar',
                'shift_type': self.shift_type.pk,
                'start': '2099-06-10 18:00:00',
                'end': '2099-06-10 21:00:00',
                'required_users': 1,
                'max_users': 3,
                'additional_infos': '',
                'locked': False,
            },
        )
        created = Shift.objects.get(name='Created Shift')
        self.assertRedirects(create_post, reverse('shift', args=[created.pk]), fetch_redirect_response=False)

        update_post = self.client.post(
            reverse('shift_update', args=[created.pk]),
            {
                'name': 'Updated Shift',
                'place': 'Main Hall',
                'shift_type': self.shift_type.pk,
                'start': '2099-06-10 18:00:00',
                'end': '2099-06-10 22:00:00',
                'required_users': 1,
                'max_users': 3,
                'additional_infos': 'Updated info',
                'locked': False,
            },
        )
        self.assertRedirects(update_post, reverse('shift', args=[created.pk]), fetch_redirect_response=False)
        created.refresh_from_db()
        self.assertEqual(created.name, 'Updated Shift')

        # Shifts with System type can only be edited by global organizations.admin.
        system_type = ShiftType.objects.create(organization=self.organization, name='System', color='#000080')
        created.shift_type = system_type
        created.save()
        self.assertEqual(self.client.get(reverse('shift_update', args=[created.pk])).status_code, 403)

        self.client.force_login(self.global_admin)
        sys_update = self.client.post(
            reverse('shift_update', args=[created.pk]),
            {
                'name': 'Admin Updated System Shift',
                'place': 'Main Hall',
                'shift_type': system_type.pk,
                'start': '2099-06-10 18:00:00',
                'end': '2099-06-10 22:00:00',
                'required_users': 1,
                'max_users': 3,
                'additional_infos': '',
                'locked': False,
            },
        )
        self.assertRedirects(sys_update, reverse('shift', args=[created.pk]), fetch_redirect_response=False)

    def test_create_shift_from_template_group_copies_permissions(self) -> None:
        template_group = ShiftTemplateGroup.objects.get(pk=1)
        ParticipationPermission.objects.create_for_instance(
            template_group,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )

        self.client.force_login(self.member)
        response = self.client.post(
            reverse('shift_create_from_template', args=[self.organization.pk]),
            {'template_group': template_group.pk, 'date_field': '2099-07-15'},
        )
        self.assertRedirects(response, self.organization.get_absolute_url(), fetch_redirect_response=False)

        created_shifts = Shift.objects.filter(
            organization=self.organization,
            start__date__in=[date(2099, 7, 15), date(2099, 7, 16)],
        )
        self.assertEqual(created_shifts.count(), template_group.shifts.count())
        for shift in created_shifts:
            self.assertEqual(
                ParticipationPermission.objects.get_best_for_instance_and_user(shift, self.outsider),
                ParticipationPermissionType.ShiftDetails,
            )
