from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.organizations.forms.membership import MembershipForm, MembershipTypeForm
from shiftings.organizations.models import Membership, MembershipType, Organization, OrganizationDummyUser


class _BaseMembershipTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.org_admin = User.objects.get(username='elliot')
        self.member = User.objects.get(username='jd')
        self.outsider = User.objects.get(username='jordan')


class MembershipAndTypeFormsTest(_BaseMembershipTest):
    def test_membership_form_hides_admin_type_from_non_admin(self) -> None:
        form = MembershipForm(user=self.member, initial={'organization': self.organization})

        type_pks = set(form.fields['type'].queryset.values_list('pk', flat=True))
        admin_type = MembershipType.objects.get(organization=self.organization, admin=True)
        self.assertNotIn(admin_type.pk, type_pks)

    def test_membership_form_clean_user_resolves_and_rejects_unknown(self) -> None:
        default_type = self.organization.default_membership_type
        valid_form = MembershipForm(
            user=self.org_admin,
            data={
                'organization': self.organization.pk,
                'type': default_type.pk,
                'user': self.outsider.username,
                'group': '',
            },
            initial={'organization': self.organization},
        )
        self.assertTrue(valid_form.is_valid())
        self.assertEqual(valid_form.cleaned_data['user'], self.outsider)

        invalid_form = MembershipForm(
            user=self.org_admin,
            data={
                'organization': self.organization.pk,
                'type': default_type.pk,
                'user': 'unknown-user',
                'group': '',
            },
            initial={'organization': self.organization},
        )
        self.assertFalse(invalid_form.is_valid())
        self.assertEqual(invalid_form.errors['user'], ['The user you entered could not be found.'])

    def test_membership_model_clean_and_helpers(self) -> None:
        default_type = self.organization.default_membership_type
        group = Group.objects.get(pk=1)
        gooch = User.objects.get(username='gooch')

        with self.assertRaises(ValidationError):
            Membership(organization=self.organization, type=default_type).full_clean()

        with self.assertRaises(ValidationError):
            Membership(organization=self.organization, type=default_type, user=self.member, group=group).full_clean()

        user_membership = Membership.objects.get(organization=self.organization, user=self.member)
        group_membership = Membership.objects.get(organization=self.organization, group=group)

        self.assertEqual(user_membership.user_pks, [self.member.pk])
        self.assertEqual(group_membership.user_pks, [gooch.pk])
        self.assertTrue(group_membership.is_member(gooch))
        self.assertEqual(str(group_membership), 'Music')

    def test_membership_type_form_permissions_enabled_only_for_admin_on_non_admin_type(self) -> None:
        helper_type = MembershipType.objects.get(pk=3)
        admin_type = MembershipType.objects.get(organization=self.organization, admin=True)

        admin_form = MembershipTypeForm(is_admin=True, instance=helper_type)
        self.assertFalse(admin_form.fields['permissions'].disabled)
        self.assertGreater(admin_form.fields['permissions'].queryset.count(), 0)

        non_admin_form = MembershipTypeForm(is_admin=False, instance=helper_type)
        self.assertTrue(non_admin_form.fields['permissions'].disabled)

        admin_type_form = MembershipTypeForm(is_admin=True, instance=admin_type)
        self.assertTrue(admin_type_form.fields['permissions'].disabled)


class MembershipAndClaimViewsIntegrationTest(_BaseMembershipTest):
    def setUp(self) -> None:
        super().setUp()
        self.default_type = self.organization.default_membership_type
        self.default_type.permissions.add(
            Permission.objects.get(codename='edit_members'),
            Permission.objects.get(codename='edit_membership_types'),
        )

    def test_add_and_remove_member_respects_admin_protection(self) -> None:
        self.client.force_login(self.member)
        add_resp = self.client.post(
            reverse('membership_add_member', kwargs={'org_pk': self.organization.pk}),
            {
                'organization': self.organization.pk,
                'type': self.default_type.pk,
                'user': self.outsider.username,
                'group': '',
            },
        )
        self.assertRedirects(
            add_resp,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        added = Membership.objects.get(organization=self.organization, user=self.outsider)

        admin_membership = Membership.objects.get(organization=self.organization, type__admin=True)
        blocked_resp = self.client.post(
            reverse('membership_remove', kwargs={'org_pk': self.organization.pk, 'member_pk': admin_membership.pk})
        )
        self.assertEqual(blocked_resp.status_code, 403)
        self.assertTrue(Membership.objects.filter(pk=admin_membership.pk).exists())

        remove_resp = self.client.post(
            reverse('membership_remove', kwargs={'org_pk': self.organization.pk, 'member_pk': added.pk}),
            follow=True,
        )
        self.assertEqual(remove_resp.status_code, 200)
        self.assertFalse(Membership.objects.filter(pk=added.pk).exists())
        self.assertTrue(any('Membership removed' in str(msg) for msg in get_messages(remove_resp.wsgi_request)))

    def test_membership_type_crud_and_system_type_deletion_guards(self) -> None:
        self.client.force_login(self.org_admin)
        perm = Permission.objects.get(codename='see_members')
        create_resp = self.client.post(
            reverse('membership_type_add', kwargs={'org_pk': self.organization.pk}),
            {'organization': self.organization.pk, 'name': 'Volunteer', 'permissions': [perm.pk]},
        )
        self.assertRedirects(
            create_resp,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        created_type = MembershipType.objects.get(organization=self.organization, name='Volunteer')
        self.assertIn(perm, created_type.permissions.all())

        edit_resp = self.client.post(
            reverse('membership_type_edit', kwargs={'org_pk': self.organization.pk, 'member_pk': created_type.pk}),
            {'organization': self.organization.pk, 'name': 'Senior Volunteer', 'permissions': []},
        )
        self.assertRedirects(
            edit_resp,
            reverse('organization_admin', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        created_type.refresh_from_db()
        self.assertEqual(created_type.name, 'Senior Volunteer')

        admin_type = MembershipType.objects.get(organization=self.organization, admin=True)
        for protected in (admin_type, self.default_type):
            resp = self.client.post(
                reverse('membership_type_remove', kwargs={'org_pk': self.organization.pk, 'member_pk': protected.pk})
            )
            self.assertEqual(resp.status_code, 403)
            self.assertTrue(MembershipType.objects.filter(pk=protected.pk).exists())

        delete_resp = self.client.post(
            reverse('membership_type_remove', kwargs={'org_pk': self.organization.pk, 'member_pk': created_type.pk})
        )
        self.assertRedirects(delete_resp, self.organization.get_absolute_url(), fetch_redirect_response=False)
        self.assertFalse(MembershipType.objects.filter(pk=created_type.pk).exists())

    def test_claim_and_unclaim_dummy_user_permissions(self) -> None:
        dummy = OrganizationDummyUser.objects.create(
            username='dummy-one',
            first_name='Dummy',
            last_name='One',
            organization=self.organization,
        )

        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.get(reverse('claim_user_list', kwargs={'org_pk': self.organization.pk})).status_code,
            403,
        )

        self.client.force_login(self.member)
        list_resp = self.client.get(reverse('claim_user_list', kwargs={'org_pk': self.organization.pk}))
        self.assertEqual(list_resp.status_code, 200)
        self.assertIn(dummy, list(list_resp.context['users']))

        claim_resp = self.client.post(reverse('claim_user', kwargs={'org_pk': self.organization.pk, 'pk': dummy.pk}))
        self.assertRedirects(
            claim_resp,
            reverse('claim_user_list', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        dummy.refresh_from_db()
        self.assertEqual(dummy.claimed_by, self.member.baseuser_ptr)
        self.assertFalse(dummy.can_be_claimed())

        # Already claimed cannot be claimed again; non-admin cannot unclaim.
        self.assertEqual(
            self.client.post(
                reverse('claim_user', kwargs={'org_pk': self.organization.pk, 'pk': dummy.pk})
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse('unclaim_user', kwargs={'org_pk': self.organization.pk, 'pk': dummy.pk})
            ).status_code,
            403,
        )

        self.client.force_login(self.org_admin)
        unclaim_resp = self.client.post(
            reverse('unclaim_user', kwargs={'org_pk': self.organization.pk, 'pk': dummy.pk})
        )
        self.assertRedirects(
            unclaim_resp,
            reverse('claim_user_list', args=[self.organization.pk]),
            fetch_redirect_response=False,
        )
        dummy.refresh_from_db()
        self.assertIsNone(dummy.claimed_by)
        self.assertTrue(dummy.can_be_claimed())
