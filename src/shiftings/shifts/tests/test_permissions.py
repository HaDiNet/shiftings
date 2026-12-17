from datetime import date, datetime, timedelta

from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.events.models import Event
from shiftings.organizations.models import Organization
from shiftings.shifts.forms.permission import ParticipationPermissionForm, ParticipationPermissionFormSet
from shiftings.shifts.models import (
    ParticipationPermission,
    ParticipationPermissionType,
    Shift,
    ShiftTemplateGroup,
    ShiftType,
)
from shiftings.shifts.views.permission import EventParticipationPermissionEditView


class ParticipationPermissionHierarchyTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        shift_type = ShiftType.objects.filter(organization=self.organization).first()
        self.event = Event.objects.create(
            organization=self.organization,
            name='Permission Event',
            start_date=date.today() + timedelta(days=1),
            end_date=date.today() + timedelta(days=3),
        )
        start = datetime.now().replace(microsecond=0) + timedelta(days=2)
        self.shift = Shift.objects.create(
            organization=self.organization,
            event=self.event,
            shift_type=shift_type,
            name='Permission Test Shift',
            place='K1 Bar',
            start=start,
            end=start + timedelta(hours=2),
            required_users=1,
            max_users=3,
        )
        self.outsider = User.objects.get(username='jordan')
        self.member = User.objects.get(username='jd')
        self.global_admin = User.objects.get(username='perry')

    def test_manager_helpers_and_admin_bypass(self) -> None:
        self.assertEqual(ParticipationPermission.objects.filter_instance(None).count(), 0)
        self.assertEqual(
            ParticipationPermission.objects.get_best_for_instance_and_user(self.shift, self.outsider),
            ParticipationPermissionType.NoPermission,
        )
        self.assertEqual(
            ParticipationPermission.objects.get_best_for_instance_and_user(self.shift, self.global_admin),
            ParticipationPermissionType.Participate,
        )
        self.assertEqual(
            ParticipationPermission.objects.get_best_for_user(self.global_admin, self.shift),
            ParticipationPermissionType.Participate,
        )

        perm = ParticipationPermission.objects.create_for_instance(
            self.organization,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )
        self.assertEqual(
            ParticipationPermission.objects.get_for_instance(self.organization, None),
            perm,
        )
        self.assertEqual(
            ParticipationPermission.objects.get_best_for_instance_and_user(self.organization, self.outsider),
            ParticipationPermissionType.ShiftDetails,
        )

        copied = perm.create_copy_for(self.shift)
        self.assertEqual(copied.permission_type, ParticipationPermissionType.ShiftDetails)
        self.assertEqual(copied.referred_object, self.shift)

    def test_permission_levels_enforce_view_and_join_boundaries(self) -> None:
        detail_url = reverse('shift', args=[self.shift.pk])
        add_me_url = reverse('add_participant_self', args=[self.shift.pk])
        self.client.force_login(self.outsider)

        # NoPermission
        self.assertFalse(self.shift.can_see(self.outsider))
        self.assertEqual(self.client.get(detail_url).status_code, 403)
        self.assertEqual(self.client.post(add_me_url, {'user': self.outsider.pk}).status_code, 403)

        # Existence -> can_see True, still 403 on details
        perm = ParticipationPermission.objects.create_for_instance(
            self.shift,
            organization=None,
            permission_type_field=ParticipationPermissionType.Existence,
        )
        self.assertTrue(self.shift.can_see(self.outsider))
        self.assertFalse(self.shift.can_see_details(self.outsider))
        self.assertEqual(self.client.get(detail_url).status_code, 403)

        # ShiftDetails -> detail view 200, participants hidden, cannot join
        perm.permission_type_field = ParticipationPermissionType.ShiftDetails
        perm.save()
        detail_resp = self.client.get(detail_url)
        self.assertEqual(detail_resp.status_code, 200)
        self.assertFalse(detail_resp.context['can_see_participants'])
        self.assertEqual(self.client.post(add_me_url, {'user': self.outsider.pk}).status_code, 403)

        # ShiftParticipants -> participants visible, still cannot join
        perm.permission_type_field = ParticipationPermissionType.ShiftParticipants
        perm.save()
        part_resp = self.client.get(detail_url)
        self.assertTrue(part_resp.context['can_see_participants'])
        self.assertEqual(self.client.post(add_me_url, {'user': self.outsider.pk}).status_code, 403)

        # Participate -> can join, then can_participate turns False
        perm.permission_type_field = ParticipationPermissionType.Participate
        perm.save()
        self.assertTrue(self.shift.can_participate(self.outsider))
        join_resp = self.client.post(add_me_url, {'user': self.outsider.pk, 'display_name': ''})
        self.assertRedirects(join_resp, detail_url, fetch_redirect_response=False)
        self.assertTrue(self.shift.is_participant(self.outsider))
        self.assertFalse(self.shift.can_participate(self.outsider))

    def test_permissions_inherit_from_organization_and_event(self) -> None:
        ParticipationPermission.objects.create_for_instance(
            self.organization,
            organization=None,
            permission_type_field=ParticipationPermissionType.Existence,
        )
        ParticipationPermission.objects.create_for_instance(
            self.event,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )

        self.assertEqual(
            self.shift.get_user_permission(self.outsider),
            ParticipationPermissionType.ShiftDetails,
        )
        self.assertEqual(self.shift.get_user_permission(self.member), ParticipationPermissionType.Participate)


class ParticipationPermissionFormAndViewsTest(TestCase):
    fixtures = ['user', 'organization', 'shift']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.event = Event.objects.create(
            organization=self.organization,
            name='Permission Form Event',
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 2),
        )
        self.shift = Shift.objects.create(
            organization=self.organization,
            event=self.event,
            name='Form Shift',
            start=datetime(2026, 5, 1, 10, 0),
            end=datetime(2026, 5, 1, 12, 0),
        )
        self.org_admin = User.objects.get(username='elliot')
        self.member = User.objects.get(username='jd')
        self.global_admin = User.objects.get(username='perry')

    def test_form_rejects_redundant_direct_and_inherited_permissions(self) -> None:
        other_org = Organization.objects.create(name='Permission Form Org A')
        third_org = Organization.objects.create(name='Permission Form Org B')
        ParticipationPermission.objects.create_for_instance(
            self.shift,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftParticipants,
        )
        same_obj_form = ParticipationPermissionForm(
            related_object=self.shift,
            data={
                'organization': other_org.pk,
                'permission_type_field': ParticipationPermissionType.Existence,
            },
        )
        self.assertFalse(same_obj_form.is_valid())
        self.assertIn('permission_type_field', same_obj_form.errors)

        ParticipationPermission.objects.create_for_instance(
            self.organization,
            organization=other_org,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )
        inherited_org_form = ParticipationPermissionForm(
            related_object=self.event,
            data={
                'organization': other_org.pk,
                'permission_type_field': ParticipationPermissionType.ShiftDetails,
            },
        )
        self.assertFalse(inherited_org_form.is_valid())
        self.assertIn('permission_type_field', inherited_org_form.errors)

        ParticipationPermission.objects.create_for_instance(
            self.organization,
            organization=None,
            permission_type_field=ParticipationPermissionType.ShiftDetails,
        )
        inherited_all_form = ParticipationPermissionForm(
            related_object=self.event,
            data={
                'organization': third_org.pk,
                'permission_type_field': ParticipationPermissionType.Existence,
            },
        )
        self.assertFalse(inherited_all_form.is_valid())
        self.assertIn('permission_type_field', inherited_all_form.errors)

    def test_formset_rejects_duplicate_orgs_all_users_and_redundant_entries(self) -> None:
        other_org = Organization.objects.create(name='Permission Formset Org A')
        third_org = Organization.objects.create(name='Permission Formset Org B')
        content_type = ContentType.objects.get_for_model(self.shift)
        perm_one = ParticipationPermission.objects.create(
            referred_content_type=content_type,
            referred_object_id=self.shift.pk,
            organization=other_org,
            permission_type_field=ParticipationPermissionType.Existence,
        )
        perm_two = ParticipationPermission.objects.create(
            referred_content_type=content_type,
            referred_object_id=self.shift.pk,
            organization=third_org,
            permission_type_field=ParticipationPermissionType.Participate,
        )
        queryset = ParticipationPermission.objects.filter(pk__in=[perm_one.pk, perm_two.pk])

        def build_formset(org0: str, perm0: int, org1: str, perm1: int):
            return ParticipationPermissionFormSet(
                data={
                    'form-TOTAL_FORMS': '2',
                    'form-INITIAL_FORMS': '2',
                    'form-MIN_NUM_FORMS': '0',
                    'form-MAX_NUM_FORMS': '1000',
                    'form-0-id': str(perm_one.pk),
                    'form-0-organization': org0,
                    'form-0-permission_type_field': str(perm0),
                    'form-1-id': str(perm_two.pk),
                    'form-1-organization': org1,
                    'form-1-permission_type_field': str(perm1),
                },
                queryset=queryset,
                form_kwargs={'related_object': self.shift},
            )

        dup_org_fs = build_formset(
            str(other_org.pk),
            ParticipationPermissionType.Existence.value,
            str(other_org.pk),
            ParticipationPermissionType.ShiftDetails.value,
        )
        self.assertFalse(dup_org_fs.is_valid())
        self.assertTrue(any('organization' in form.errors for form in dup_org_fs.forms))

        dup_all_fs = build_formset(
            '',
            ParticipationPermissionType.Existence.value,
            '',
            ParticipationPermissionType.ShiftDetails.value,
        )
        self.assertFalse(dup_all_fs.is_valid())
        self.assertTrue(any('organization' in form.errors for form in dup_all_fs.forms))

        shadowed_fs = build_formset(
            '',
            ParticipationPermissionType.ShiftParticipants.value,
            str(third_org.pk),
            ParticipationPermissionType.ShiftDetails.value,
        )
        self.assertFalse(shadowed_fs.is_valid())
        self.assertTrue(any('permission_type_field' in form.errors for form in shadowed_fs.forms))

    def test_permission_edit_views_require_admin_and_save_formset(self) -> None:
        template_group = ShiftTemplateGroup.objects.get(pk=1)
        targets = [
            (
                'org_part_permissions_edit',
                {'pk': self.organization.pk},
                self.organization,
                ParticipationPermissionType.Existence,
            ),
            (
                'template_group_update_permissions',
                {'pk': template_group.pk},
                template_group,
                ParticipationPermissionType.ShiftDetails,
            ),
            ('shift_part_permissions_edit', {'pk': self.shift.pk}, self.shift, ParticipationPermissionType.Participate),
        ]

        self.client.force_login(self.member)
        for url_name, kwargs, _, _ in targets:
            with self.subTest(role='member', url_name=url_name):
                self.assertEqual(self.client.get(reverse(url_name, kwargs=kwargs)).status_code, 403)

        self.client.force_login(self.global_admin)
        for url_name, kwargs, obj, perm_level in targets:
            with self.subTest(role='admin', url_name=url_name):
                url = reverse(url_name, kwargs=kwargs)
                self.assertEqual(self.client.get(url).status_code, 200)
                post_resp = self.client.post(
                    url,
                    {
                        'form-TOTAL_FORMS': '1',
                        'form-INITIAL_FORMS': '0',
                        'form-MIN_NUM_FORMS': '0',
                        'form-MAX_NUM_FORMS': '1000',
                        'form-0-id': '',
                        'form-0-organization': '',
                        'form-0-permission_type_field': str(perm_level.value),
                    },
                )
                self.assertRedirects(post_resp, obj.get_absolute_url(), fetch_redirect_response=False)
                self.assertTrue(
                    ParticipationPermission.objects.filter_instance(obj)
                    .filter(permission_type_field=perm_level)
                    .exists()
                )

    def test_event_participation_permission_edit_view_context(self) -> None:
        ParticipationPermission.objects.create_for_instance(
            self.organization,
            organization=None,
            permission_type_field=ParticipationPermissionType.Existence,
        )
        request = RequestFactory().get('/events/1/permissions/')
        SessionMiddleware(lambda _request: None).process_request(request)
        request.session.save()
        request.user = self.org_admin

        response = EventParticipationPermissionEditView.as_view()(request, pk=self.event.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context_data['object'], self.event)
        self.assertEqual(response.context_data['inherited_permissions'].count(), 1)
