import json
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.organizations.models import Organization, OrganizationDummyUser
from shiftings.shifts.forms.recurring import RecurringShiftForm
from shiftings.shifts.models import (
    OrganizationSummarySettings,
    Participant,
    ParticipationPermission,
    ParticipationPermissionType,
    RecurringShift,
    Shift,
    ShiftTemplate,
    ShiftTemplateGroup,
    ShiftType,
    ShiftTypeGroup,
)
from shiftings.shifts.models.recurring import ProblemHandling
from shiftings.shifts.templatetags.shifts import member_shift_summary
from shiftings.shifts.utils.time_frame import TimeFrameType
from shiftings.utils.time.month import Month
from shiftings.utils.time.week import WeekDay


class TimeFrameAndRecurringShiftModelTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.template_group = ShiftTemplateGroup.objects.get(pk=1)

    def _form_payload(self, **overrides: object) -> dict[str, object]:
        payload: dict[str, object] = {
            'name': 'Recurring Bar',
            'organization': self.organization.pk,
            'time_frame_field': TimeFrameType.EveryNthWeekday.value,
            'ordinal': 2,
            'week_day_field': WeekDay.Monday.value,
            'month_field': '',
            'first_occurrence': '2026-01-05',
            'auto_create_days': 7,
            'color': '#FD7E14',
            'template': self.template_group.pk,
            'weekend_handling_field': ProblemHandling.Ignore.value,
            'weekend_warning': '',
            'holiday_handling_field': ProblemHandling.Ignore.value,
            'holiday_warning': '',
        }
        payload.update(overrides)
        return payload

    def test_all_time_frame_types_match_expected_dates(self) -> None:
        # 5th Monday of June 2026 -> June 29; Feb 2026 has only 4 Mondays so 5th falls back to Feb 23.
        fifth_mon = RecurringShift(
            time_frame_field=TimeFrameType.NthWeekdayOfTheMonth,
            ordinal=5,
            week_day_field=WeekDay.Monday,
        )
        self.assertTrue(fifth_mon.matches_day(date(2026, 6, 29)))
        self.assertTrue(fifth_mon.matches_day(date(2026, 2, 23)))
        self.assertFalse(fifth_mon.matches_day(date(2026, 6, 22)))

        # 31st day falls back to Feb 28 in non-leap year 2026.
        day_31 = RecurringShift(time_frame_field=TimeFrameType.NthDayOfTheMonth, ordinal=31)
        self.assertTrue(day_31.matches_day(date(2026, 1, 31)))
        self.assertTrue(day_31.matches_day(date(2026, 2, 28)))
        self.assertFalse(day_31.matches_day(date(2026, 2, 27)))

        every_second_mon = RecurringShift(
            time_frame_field=TimeFrameType.EveryNthWeekday,
            ordinal=2,
            week_day_field=WeekDay.Monday,
            first_occurrence=date(2026, 1, 5),
        )
        self.assertTrue(every_second_mon.matches_day(date(2026, 1, 5)))
        self.assertFalse(every_second_mon.matches_day(date(2026, 1, 12)))
        self.assertTrue(every_second_mon.matches_day(date(2026, 1, 19)))

        # 25th workday of Feb 2026 falls back to Feb 27 (last workday of Feb 2026).
        workday_25 = RecurringShift(time_frame_field=TimeFrameType.NthWorkdayOfTheMonth, ordinal=25)
        self.assertFalse(workday_25.matches_day(date(2026, 2, 28)))
        self.assertTrue(workday_25.matches_day(date(2026, 2, 27)))

        jan_15 = RecurringShift(
            time_frame_field=TimeFrameType.NthDayOfASpecificMonth,
            month_field=Month.January,
            ordinal=15,
        )
        self.assertTrue(jan_15.matches_day(date(2026, 1, 15)))
        self.assertFalse(jan_15.matches_day(date(2026, 2, 15)))

        jan_first_workday = RecurringShift(
            time_frame_field=TimeFrameType.NthWorkdayOfASpecificMonth,
            month_field=Month.January,
            ordinal=1,
        )
        self.assertTrue(jan_first_workday.matches_day(date(2026, 1, 1)))
        self.assertFalse(jan_first_workday.matches_day(date(2026, 2, 2)))

    def test_recurring_shift_form_validation_rules(self) -> None:
        initial = {'organization': self.organization}
        self.assertTrue(RecurringShiftForm(data=self._form_payload(), initial=initial).is_valid())

        no_weekday = RecurringShiftForm(data=self._form_payload(week_day_field=''), initial=initial)
        self.assertFalse(no_weekday.is_valid())
        self.assertIn('week_day_field', no_weekday.errors)

        no_month = RecurringShiftForm(
            data=self._form_payload(
                time_frame_field=TimeFrameType.NthDayOfASpecificMonth.value,
                month_field='',
            ),
            initial=initial,
        )
        self.assertFalse(no_month.is_valid())
        self.assertIn('month_field', no_month.errors)

        no_wknd_warn = RecurringShiftForm(
            data=self._form_payload(weekend_handling_field=ProblemHandling.Warn.value),
            initial=initial,
        )
        self.assertFalse(no_wknd_warn.is_valid())
        self.assertIn('weekend_handling_field', no_wknd_warn.errors)

        no_holiday_warn = RecurringShiftForm(
            data=self._form_payload(holiday_handling_field=ProblemHandling.Cancel.value),
            initial=initial,
        )
        self.assertFalse(no_holiday_warn.is_valid())
        self.assertIn('holiday_handling_field', no_holiday_warn.errors)

    def test_create_shifts_handling_idempotency_and_permissions(self) -> None:
        ParticipationPermission.objects.create_for_instance(
            self.template_group,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )
        recurring = RecurringShift.objects.create(
            name='Weekly Rule',
            organization=self.organization,
            time_frame_field=TimeFrameType.NthDayOfTheMonth,
            ordinal=1,
            first_occurrence=date(2026, 2, 1),
            template=self.template_group,
            weekend_handling_field=ProblemHandling.Warn,
            weekend_warning='Weekend notice',
            holiday_handling_field=ProblemHandling.Warn,
            holiday_warning='Holiday notice',
        )

        # Before first_occurrence -> creates nothing.
        recurring.create_shifts(date(2026, 1, 1))
        self.assertEqual(recurring.created_shifts.count(), 0)

        # Feb 1 2026 is a Sunday -> creates shifts with weekend warning and copies permissions.
        recurring.create_shifts(date(2026, 2, 1))
        expected_count = self.template_group.shifts.count()
        self.assertEqual(recurring.created_shifts.count(), expected_count)
        self.assertTrue(recurring.shifts_exist(date(2026, 2, 1)))
        for shift in recurring.created_shifts.all():
            self.assertEqual(shift.warnings, 'Weekend notice')
            self.assertTrue(ParticipationPermission.objects.filter_instance(shift).exists())

        # Calling create_shifts again is idempotent.
        recurring.create_shifts(date(2026, 2, 1))
        self.assertEqual(recurring.created_shifts.count(), expected_count)

        # Cancel on weekend skips creation.
        recurring.weekend_handling_field = ProblemHandling.Cancel
        recurring.save()
        recurring.create_shifts(date(2026, 3, 1))
        self.assertEqual(recurring.created_shifts.count(), expected_count)

        # New Year's Day (DE-BW holiday) triggers holiday warning / cancel.
        holiday_rule = RecurringShift.objects.create(
            name='Holiday Rule',
            organization=self.organization,
            time_frame_field=TimeFrameType.NthDayOfTheMonth,
            ordinal=1,
            first_occurrence=date(2026, 1, 1),
            template=self.template_group,
            holiday_handling_field=ProblemHandling.Warn,
            holiday_warning='Public holiday',
        )
        holiday_rule.create_shifts(date(2026, 1, 1))
        self.assertEqual(holiday_rule.created_shifts.first().warnings, 'Public holiday')


class RecurringTemplateTypeAndSummaryViewsTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.org_admin = User.objects.get(username='elliot')
        self.member = User.objects.get(username='jd')
        self.organization.default_membership_type.permissions.add(
            Permission.objects.get(codename='edit_recurring_shifts')
        )

    def test_recurring_shift_crud_and_manual_create_shifts(self) -> None:
        template_group = ShiftTemplateGroup.objects.get(pk=1)
        self.client.force_login(self.member)

        payload = {
            'name': 'Monthly Meeting',
            'time_frame_field': TimeFrameType.NthDayOfTheMonth.value,
            'ordinal': 10,
            'week_day_field': '',
            'month_field': '',
            'first_occurrence': '2099-01-10',
            'auto_create_days': 14,
            'color': '#0D6EFD',
            'template': template_group.pk,
            'weekend_handling_field': ProblemHandling.Ignore.value,
            'weekend_warning': '',
            'holiday_handling_field': ProblemHandling.Ignore.value,
            'holiday_warning': '',
        }
        create_resp = self.client.post(reverse('recurring_shift_create', args=[self.organization.pk]), payload)
        recurring = RecurringShift.objects.get(name='Monthly Meeting')
        self.assertRedirects(
            create_resp, reverse('recurring_shift', args=[recurring.pk]), fetch_redirect_response=False
        )

        detail_resp = self.client.get(reverse('recurring_shift', args=[recurring.pk]))
        self.assertEqual(detail_resp.status_code, 200)

        update_resp = self.client.post(
            reverse('recurring_shift_update', args=[recurring.pk]),
            {**payload, 'name': 'Monthly Meeting Renamed'},
        )
        self.assertRedirects(
            update_resp, reverse('recurring_shift', args=[recurring.pk]), fetch_redirect_response=False
        )
        recurring.refresh_from_db()
        self.assertEqual(recurring.name, 'Monthly Meeting Renamed')

        get_blocked = self.client.get(reverse('recurring_create_shifts', args=[recurring.pk]))
        self.assertRedirects(get_blocked, recurring.get_absolute_url(), fetch_redirect_response=False)

        bad_date = self.client.post(reverse('recurring_create_shifts', args=[recurring.pk]), {'create_date': 'bad'})
        self.assertRedirects(bad_date, recurring.get_absolute_url(), fetch_redirect_response=False)

        ok_date = self.client.post(
            reverse('recurring_create_shifts', args=[recurring.pk]),
            {'create_date': '2099-01-10'},
        )
        self.assertRedirects(ok_date, reverse('overview_day', args=['2099-01-10']), fetch_redirect_response=False)
        self.assertEqual(recurring.created_shifts.count(), template_group.shifts.count())

        delete_resp = self.client.post(reverse('recurring_shift_delete', args=[recurring.pk]))
        self.assertRedirects(
            delete_resp,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(RecurringShift.objects.filter(pk=recurring.pk).exists())

    def test_template_group_and_templates_formset_workflow(self) -> None:
        self.client.force_login(self.member)
        create_resp = self.client.post(
            reverse('shift_template_group_create', args=[self.organization.pk]),
            {'name': 'Festival Setup', 'place': 'Courtyard', 'start_time': '10:00'},
        )
        group = ShiftTemplateGroup.objects.get(name='Festival Setup')
        self.assertRedirects(create_resp, group.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(self.client.get(group.get_absolute_url()).status_code, 200)

        shift_type = ShiftType.objects.get(pk=1)
        formset_resp = self.client.post(
            reverse('template_group_update_shifts', args=[group.pk]),
            {
                'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '0',
                'form-MIN_NUM_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-0-id': '',
                'form-0-name': 'Setup Slot',
                'form-0-shift_type': str(shift_type.pk),
                'form-0-start_delay': '15',
                'form-0-duration': '90',
                'form-0-required_users': '1',
                'form-0-max_users': '3',
                'form-0-additional_infos': '',
            },
        )
        self.assertRedirects(formset_resp, group.get_absolute_url(), fetch_redirect_response=False)
        created_tpl = ShiftTemplate.objects.get(group=group, name='Setup Slot')
        self.assertEqual(created_tpl.start_delay, timedelta(minutes=15))
        self.assertEqual(created_tpl.duration, timedelta(minutes=90))

        del_resp = self.client.post(reverse('shift_template_group_delete', args=[group.pk]))
        self.assertRedirects(
            del_resp,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(ShiftTemplateGroup.objects.filter(pk=group.pk).exists())

    def test_shift_type_and_group_management_views(self) -> None:
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('shift_type_create', args=[self.organization.pk])).status_code, 403)

        self.client.force_login(self.org_admin)
        # Cannot name a ShiftType 'System' or edit an existing 'System' ShiftType.
        sys_form_resp = self.client.post(
            reverse('shift_type_create', args=[self.organization.pk]),
            {'name': 'System', 'color': '#198754'},
        )
        self.assertEqual(sys_form_resp.status_code, 200)
        system_type = ShiftType.objects.create(organization=self.organization, name='System', color='#000080')
        self.assertEqual(self.client.get(reverse('shift_type_update', args=[system_type.pk])).status_code, 403)

        create_type = self.client.post(
            reverse('shift_type_create', args=[self.organization.pk]),
            {'name': 'Cleanup', 'color': '#198754'},
        )
        self.assertRedirects(
            create_type,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        cleanup_type = ShiftType.objects.get(organization=self.organization, name='Cleanup')

        create_group = self.client.post(
            reverse('shift_type_group_create', args=[self.organization.pk]),
            {'name': 'Logistics', 'shift_types': [cleanup_type.pk]},
        )
        self.assertRedirects(
            create_group,
            reverse('organization_settings', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        cleanup_type.refresh_from_db()
        logistics_group = ShiftTypeGroup.objects.get(organization=self.organization, name='Logistics')
        self.assertEqual(cleanup_type.group, logistics_group)

        initial_order = logistics_group.order
        self.client.post(reverse('shift_type_group_move_up', args=[logistics_group.pk]))
        logistics_group.refresh_from_db()
        self.assertEqual(logistics_group.order, initial_order - 1)

        self.client.post(reverse('shift_type_group_move_down', args=[logistics_group.pk]))
        logistics_group.refresh_from_db()
        self.assertEqual(logistics_group.order, initial_order)

        self.assertEqual(
            self.client.get(reverse('shift_type_groups', args=[self.organization.pk])).status_code,
            200,
        )
        self.client.post(reverse('shift_type_group_remove', args=[logistics_group.pk]))
        self.assertFalse(ShiftTypeGroup.objects.filter(pk=logistics_group.pk).exists())
        self.client.post(reverse('shift_type_delete', args=[cleanup_type.pk]))
        self.assertFalse(ShiftType.objects.filter(pk=cleanup_type.pk).exists())

    def test_organization_shift_summary_view_and_settings(self) -> None:
        dummy = OrganizationDummyUser.objects.create(
            username='summary-dummy',
            first_name='Summary',
            organization=self.organization,
            claimed_by=self.member,
        )
        past_shift = Shift.objects.create(
            organization=self.organization,
            shift_type=ShiftType.objects.get(pk=1),
            name='Summary Past Shift',
            start=datetime.now() - timedelta(days=2),
            end=datetime.now() - timedelta(days=2) + timedelta(hours=2),
        )
        past_shift.participants.add(Participant.objects.create(user=dummy))

        self.client.force_login(self.member)
        summary_resp = self.client.get(
            reverse('organization_shift_summary', args=[self.organization.pk]),
            {'time_range': '999', 'year': str(date.today().year), 'month': str(date.today().month)},
        )
        self.assertEqual(summary_resp.status_code, 200)
        self.assertIn('J.D.', summary_resp.content.decode())

        req = RequestFactory().get('/')
        req.user = self.member
        tag_ctx = member_shift_summary(
            {'request': req},
            self.organization,
            show_all_users=False,
            show_future_shifts=False,
        )
        members_by_pk = {entry['pk']: entry for entry in tag_ctx['members']}
        self.assertEqual(members_by_pk[self.member.pk]['total'], 1)

        settings_obj = OrganizationSummarySettings.objects.get(organization=self.organization)
        self.client.force_login(self.org_admin)
        settings_resp = self.client.post(
            reverse('edit_summary_settings', args=[settings_obj.pk]),
            {'default_time_range_type': '1', 'other_shifts_group_name': 'Misc'},
        )
        self.assertRedirects(
            settings_resp,
            reverse('organization_settings', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        settings_obj.refresh_from_db()
        self.assertEqual(settings_obj.other_shifts_group_name, 'Misc')


class ShiftsManagementCommandsTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def test_create_recurring_shifts_command(self) -> None:
        organization = Organization.objects.get(pk=1)
        template_group = ShiftTemplateGroup.objects.get(pk=1)
        today = date.today()
        rule = RecurringShift.objects.create(
            name='Daily Trigger Rule',
            organization=organization,
            time_frame_field=TimeFrameType.NthDayOfTheMonth,
            ordinal=today.day,
            first_occurrence=today,
            auto_create_days=2,
            template=template_group,
        )

        stdout = StringIO()
        call_command('create_recurring_shifts', shift=999999, stdout=stdout)
        self.assertIn('does not exist', stdout.getvalue())

        call_command('create_recurring_shifts', shift=rule.pk, days=2)
        self.assertEqual(rule.created_shifts.count(), template_group.shifts.count())

    def test_import_shifts_command_imports_json_and_validates_inputs(self) -> None:
        organization = Organization.objects.get(pk=1)
        with TemporaryDirectory() as tmp_dir:
            bad_json_path = Path(tmp_dir) / 'bad.json'
            bad_json_path.write_text(json.dumps({'not': 'a list'}), encoding='utf-8')
            bad_stderr = StringIO()
            call_command('import_shifts', path=bad_json_path, organization=organization.pk, stderr=bad_stderr)
            self.assertIn('not a valid json list', bad_stderr.getvalue())

            good_json_path = Path(tmp_dir) / 'shifts.json'
            good_json_path.write_text(
                json.dumps(
                    [
                        {
                            'name': 'Imported Night Shift',
                            'date': '2026-06-01',
                            'start': '22:00:00',
                            'end': '02:00:00',
                            'participants': ['Alex'],
                        }
                    ]
                ),
                encoding='utf-8',
            )
            missing_org_stderr = StringIO()
            call_command('import_shifts', path=good_json_path, organization=999999, stderr=missing_org_stderr)
            self.assertIn('not found', missing_org_stderr.getvalue())

            call_command('import_shifts', path=good_json_path, organization=organization.pk)

        imported = Shift.objects.get(organization=organization, name='Imported Night Shift')
        self.assertTrue(imported.locked)
        self.assertTrue(imported.shift_type.is_system)
        self.assertEqual(imported.start, datetime(2026, 6, 1, 22, 0))
        self.assertEqual(imported.end, datetime(2026, 6, 2, 2, 0))
        self.assertEqual(imported.participants.count(), 1)
        self.assertTrue(OrganizationDummyUser.objects.filter(first_name='Alex', organization=organization).exists())
