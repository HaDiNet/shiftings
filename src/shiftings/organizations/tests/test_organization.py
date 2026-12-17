from datetime import datetime, timedelta

from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.events.models import Event
from shiftings.organizations.backends import OrganizationPermissionBackend
from shiftings.organizations.models import Membership, MembershipType, Organization
from shiftings.shifts.models import Shift


class OrganizationTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)

    def test_is_admin(self) -> None:
        def is_admin(username: str) -> bool:
            return self.organization.is_admin(User.objects.get(username=username))

        # superuser
        self.assertTrue(is_admin('bob'))
        # staff
        self.assertTrue(is_admin('perry'))
        # organization admin
        self.assertTrue(is_admin('elliot'))
        # organization members
        self.assertFalse(is_admin('jd'))
        self.assertFalse(is_admin('turk'))
        self.assertFalse(is_admin('carla'))
        self.assertFalse(is_admin('janitor'))
        # group
        self.assertFalse(is_admin('gooch'))
        # admin group
        group = Group.objects.create(name='Test')
        jd = User.objects.get(username='jd')
        jd.groups.add(group)
        membership_type = MembershipType.objects.filter(organization=self.organization, admin=True).first()
        Membership.objects.create(organization=self.organization, type=membership_type, group=group)
        self.assertTrue(is_admin('jd'))
        # non-User instance
        self.assertFalse(self.organization.is_admin(AnonymousUser()))

    def test_is_member(self) -> None:
        def is_member(username: str) -> bool:
            return self.organization.is_member(User.objects.get(username=username))

        # superuser
        self.assertFalse(is_member('bob'))
        # staff
        self.assertFalse(is_member('perry'))
        # organization admin
        self.assertTrue(is_member('elliot'))
        # organization members
        self.assertTrue(is_member('jd'))
        self.assertTrue(is_member('turk'))
        self.assertTrue(is_member('carla'))
        self.assertTrue(is_member('janitor'))
        # group
        self.assertTrue(is_member('gooch'))

    def test_organization_permission_backend(self) -> None:
        send_mail = Permission.objects.get(codename='send_mail')
        helper_type = MembershipType.objects.get(pk=3)
        helper_type.permissions.add(send_mail)

        jd = User.objects.get(username='jd')
        carla = User.objects.get(username='carla')
        gooch = User.objects.get(username='gooch')
        outsider = User.objects.get(username='jordan')
        admin = User.objects.get(username='elliot')

        self.assertTrue(jd.has_perm('organizations.edit_events', self.organization))
        self.assertFalse(jd.has_perm('organizations.send_mail', self.organization))

        self.assertFalse(carla.has_perm('organizations.edit_events', self.organization))
        self.assertTrue(carla.has_perm('organizations.send_mail', self.organization))

        self.assertFalse(gooch.has_perm('organizations.edit_events', self.organization))
        self.assertTrue(gooch.has_perm('organizations.send_mail', self.organization))

        self.assertFalse(outsider.has_perm('organizations.edit_events', self.organization))
        self.assertFalse(outsider.has_perm('organizations.send_mail', self.organization))

        self.assertTrue(admin.has_perm('organizations.edit_events', self.organization))
        self.assertTrue(admin.has_perm('organizations.send_mail', self.organization))

    def test_permission_backend_edge_cases_and_caching(self) -> None:
        backend = OrganizationPermissionBackend()
        jd = User.objects.get(username='jd')
        bob = User.objects.get(username='bob')
        inactive = User.objects.create_user(username='inactive-org-user', password='secret', is_active=False)

        self.assertFalse(backend.has_perm(jd, 'organizations.edit_events', None))
        self.assertFalse(backend.has_perm(jd, 'organizations.edit_events', jd))
        self.assertEqual(backend.get_all_permissions(AnonymousUser(), self.organization), set())
        self.assertEqual(backend.get_all_permissions(inactive, self.organization), set())
        self.assertEqual(backend.get_all_permissions(jd, None), set())

        super_perms = backend.get_all_permissions(bob, self.organization)
        self.assertIn('organizations.edit_events', super_perms)

        first_perms = backend.get_all_permissions(jd, self.organization)
        self.assertIn('organizations.edit_events', first_perms)
        # Cached on user instance.
        self.assertIs(backend.get_all_permissions(jd, self.organization), jd._org_perm_cache[self.organization.pk])

    def test_organization_properties(self) -> None:
        self.assertEqual(self.organization.display, self.organization.name)
        self.assertEqual(self.organization.default_membership_type.pk, 2)
        self.assertEqual(self.organization.get_absolute_url(), reverse('organization', args=[self.organization.pk]))

        org_users = set(self.organization.users.values_list('username', flat=True))
        self.assertEqual(org_users, {'elliot', 'jd', 'turk', 'carla', 'janitor', 'gooch'})

        helper_users = set(
            self.organization.get_users_with_membership(MembershipType.objects.filter(pk=3)).values_list(
                'username', flat=True
            )
        )
        self.assertEqual(helper_users, {'carla', 'janitor', 'gooch'})

        future_shift = Shift.objects.create(
            organization=self.organization,
            name='Upcoming org shift',
            start=datetime.now() + timedelta(days=1),
            end=datetime.now() + timedelta(days=1, hours=2),
        )
        past_event = Event.objects.create(
            organization=self.organization,
            name='Past Event',
            start_date=datetime.now().date() - timedelta(days=5),
            end_date=datetime.now().date() - timedelta(days=4),
        )
        future_event = Event.objects.create(
            organization=self.organization,
            name='Future Event',
            start_date=datetime.now().date() + timedelta(days=1),
            end_date=datetime.now().date() + timedelta(days=2),
        )

        self.assertEqual(self.organization.next_shift, future_shift)
        self.assertEqual(self.organization.next_event, future_event)
        self.assertEqual(list(self.organization.future_events), [future_event])
        self.assertNotIn(past_event, list(self.organization.future_events))


class OrganizationPermissionBoundariesTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)

    def test_role_access_across_organization_endpoints(self) -> None:
        org_pk = self.organization.pk
        cases = [
            ('anonymous', 'organizations', {}, 302),
            ('jordan', 'organizations', {}, 403),
            ('jd', 'organizations', {}, 403),
            ('perry', 'organizations', {}, 200),
            ('bob', 'organizations', {}, 200),
            ('jordan', 'organization_create', {}, 403),
            ('elliot', 'organization_create', {}, 403),
            ('perry', 'organization_create', {}, 200),
            ('jordan', 'own_organizations', {}, 200),
            ('jd', 'own_organizations', {}, 200),
            ('jordan', 'organization', {'pk': org_pk}, 403),
            ('gooch', 'organization', {'pk': org_pk}, 200),
            ('perry', 'organization', {'pk': org_pk}, 200),
            ('jordan', 'organization_admin', {'pk': org_pk}, 403),
            ('carla', 'organization_admin', {'pk': org_pk}, 200),
            ('jd', 'organization_admin', {'pk': org_pk}, 200),
            ('elliot', 'organization_admin', {'pk': org_pk}, 200),
            ('jd', 'organization_settings', {'pk': org_pk}, 403),
            ('elliot', 'organization_settings', {'pk': org_pk}, 200),
            ('perry', 'organization_settings', {'pk': org_pk}, 200),
            ('jd', 'organization_update', {'pk': org_pk}, 403),
            ('elliot', 'organization_update', {'pk': org_pk}, 200),
        ]

        for role, url_name, kwargs, expected_status in cases:
            with self.subTest(role=role, url_name=url_name):
                self.client.logout()
                if role != 'anonymous':
                    self.client.force_login(User.objects.get(username=role))
                response = self.client.get(reverse(url_name, kwargs=kwargs))
                self.assertEqual(response.status_code, expected_status)
