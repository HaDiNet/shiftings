import re
from datetime import datetime, timedelta
from io import StringIO

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from shiftings.accounts.models import User
from shiftings.accounts.token import email_confirm_token_generator
from shiftings.organizations.models import Organization
from shiftings.shifts.models import Participant, Shift


class UserRegistrationAndPasswordResetE2ETest(TestCase):
    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_full_registration_email_confirmation_and_login_flow(self) -> None:
        if not settings.FEATURES.get('registration', False):
            self.skipTest('registration feature is disabled')

        reg_response = self.client.post(
            reverse('register'),
            {
                'username': 'e2e-reg-user',
                'display_name': 'E2E Registered',
                'first_name': 'E2E',
                'last_name': 'User',
                'email': 'e2e-reg@example.com',
                'phone_number': '',
                'password': 'S3cure!Passw0rd',
                'confirm_password': 'S3cure!Passw0rd',
            },
        )
        self.assertRedirects(reg_response, reverse('user_profile'), fetch_redirect_response=False)

        user = User.objects.get(username='e2e-reg-user')
        self.assertFalse(user.is_active)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['e2e-reg@example.com'])

        # Inactive user cannot log in before confirmation.
        blocked_login = self.client.post(reverse('login'), {'username': 'e2e-reg-user', 'password': 'S3cure!Passw0rd'})
        self.assertEqual(blocked_login.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

        match = re.search(r'/user/confirm_email/[^\s"\']+', mail.outbox[0].body)
        self.assertIsNotNone(match)
        assert match is not None

        confirm_response = self.client.get(match.group(0))
        self.assertEqual(confirm_response.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

        login_response = self.client.post(reverse('login'), {'username': 'e2e-reg-user', 'password': 'S3cure!Passw0rd'})
        self.assertRedirects(login_response, reverse('user_profile'), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_confirm_email_rejects_invalid_token_and_missing_user(self) -> None:
        if not settings.FEATURES.get('registration', False):
            self.skipTest('registration feature is disabled')

        user = User.objects.create_user(
            username='inactive-user',
            password='secret',
            email='inactive@example.com',
            is_active=False,
        )
        uidb64 = urlsafe_base64_encode(force_bytes(user.pk))

        invalid_token_resp = self.client.get(
            reverse('confirm_email', kwargs={'uidb64': uidb64, 'token': 'invalid-token'})
        )
        self.assertEqual(invalid_token_resp.status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

        # 3-byte ASCII encodes to 4 alphanumeric base64url chars without '=' padding.
        missing_uid = urlsafe_base64_encode(force_bytes('999'))
        missing_resp = self.client.get(reverse('confirm_email', kwargs={'uidb64': missing_uid, 'token': 'token'}))
        self.assertEqual(missing_resp.status_code, 200)

        # Sanity check that a real token activates the user when supplied directly.
        valid_token = email_confirm_token_generator.make_token(user)
        ok_resp = self.client.get(reverse('confirm_email', kwargs={'uidb64': uidb64, 'token': valid_token}))
        self.assertEqual(ok_resp.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_full_password_reset_and_login_flow(self) -> None:
        user = User.objects.create_user(
            username='reset-e2e',
            email='reset-e2e@example.com',
            password='Old!Password1',
        )

        prompt_resp = self.client.post(reverse('password_reset'), {'email': 'reset-e2e@example.com'})
        self.assertRedirects(prompt_resp, reverse('password_reset_done'), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)

        match = re.search(r'/user/password_reset/[^\s"\']+', mail.outbox[0].body)
        self.assertIsNotNone(match)
        assert match is not None

        token_resp = self.client.get(match.group(0))
        self.assertEqual(token_resp.status_code, 302)
        self.assertIn('set-password', token_resp.url)

        mismatch_resp = self.client.post(
            token_resp.url,
            {'new_password1': 'abc', 'new_password2': 'xyz'},
        )
        self.assertEqual(mismatch_resp.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password('Old!Password1'))

        confirm_resp = self.client.post(
            token_resp.url,
            {'new_password1': 'NewS3cure!Passw0rd', 'new_password2': 'NewS3cure!Passw0rd'},
        )
        self.assertRedirects(confirm_resp, reverse('password_reset_success'), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertTrue(user.check_password('NewS3cure!Passw0rd'))

        login_resp = self.client.post(reverse('login'), {'username': 'reset-e2e', 'password': 'NewS3cure!Passw0rd'})
        self.assertRedirects(login_resp, reverse('user_profile'), fetch_redirect_response=False)


class UserProfileEditDeleteAndCommandTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.organization = Organization.objects.get(pk=1)
        self.member = User.objects.get(username='carla')

    def test_profile_and_past_profile_views(self) -> None:
        anon_resp = self.client.get(reverse('user_profile'))
        self.assertRedirects(
            anon_resp,
            f"{reverse('login')}?next={reverse('user_profile')}",
            fetch_redirect_response=False,
        )

        future_shift = Shift.objects.create(
            organization=self.organization,
            name='Future profile shift',
            start=datetime.now() + timedelta(days=2),
            end=datetime.now() + timedelta(days=2, hours=2),
        )
        past_shift = Shift.objects.create(
            organization=self.organization,
            name='Past profile shift',
            start=datetime.now() - timedelta(days=2),
            end=datetime.now() - timedelta(days=2) + timedelta(hours=2),
        )
        past_shift.participants.add(Participant.objects.create(user=self.member))

        self.client.force_login(self.member)
        upcoming_resp = self.client.get(reverse('user_profile'))
        self.assertEqual(upcoming_resp.status_code, 200)
        upcoming_shifts = list(upcoming_resp.context['shifts']['object_list'])
        self.assertIn(future_shift, upcoming_shifts)
        self.assertNotIn(past_shift, upcoming_shifts)

        past_resp = self.client.get(reverse('user_profile_past'))
        self.assertEqual(past_resp.status_code, 200)
        past_shifts = list(past_resp.context['shifts']['object_list'])
        self.assertIn(past_shift, past_shifts)
        self.assertNotIn(future_shift, past_shifts)

    def test_user_edit_self_updates_profile(self) -> None:
        self.client.force_login(self.member)
        response = self.client.post(
            reverse('user_edit_self'),
            {
                'first_name': 'Carla',
                'last_name': 'Turk',
                'email': 'carla.turk@sacred-heart.org',
                'display_name': 'Nurse Espinosa',
                'phone_number': '',
            },
        )

        self.assertRedirects(response, reverse('user_profile'), fetch_redirect_response=False)
        self.member.refresh_from_db()
        self.assertEqual(self.member.display_name, 'Nurse Espinosa')
        self.assertEqual(self.member.last_name, 'Turk')

    def test_delete_self_requires_confirm_flag_and_deletes_when_confirmed(self) -> None:
        deletable = User.objects.create_user(username='delete-me', password='secret')
        self.client.force_login(deletable)

        unconfirmed = self.client.post(reverse('user_delete_self'), {'confirm': 'false'})
        self.assertRedirects(unconfirmed, reverse('user_profile'), fetch_redirect_response=False)
        self.assertTrue(User.objects.filter(pk=deletable.pk).exists())

        confirmed = self.client.post(reverse('user_delete_self'), {'confirm': 'true'})
        self.assertRedirects(confirmed, str(settings.LOGIN_URL), fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(pk=deletable.pk).exists())
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_delete_unconfirmed_users_command(self) -> None:
        expired = User.objects.create_user(
            username='expired-unconfirmed',
            first_name='Exp',
            last_name='User',
            password='secret',
            is_active=False,
        )
        User.objects.filter(pk=expired.pk).update(
            date_joined=datetime.now() - timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT + 60)
        )
        recent = User.objects.create_user(
            username='recent-unconfirmed',
            password='secret',
            is_active=False,
        )

        stdout = StringIO()
        call_command('delete_unconfirmed_users', stdout=stdout)

        self.assertFalse(User.objects.filter(pk=expired.pk).exists())
        self.assertTrue(User.objects.filter(pk=recent.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.member.pk).exists())
        self.assertIn('expired-unconfirmed', stdout.getvalue())
