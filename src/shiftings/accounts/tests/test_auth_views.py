import importlib
from json import JSONDecodeError
from unittest.mock import patch

from authlib.integrations.base_client import OAuthError
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, Group
from django.contrib.messages import get_messages
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponseRedirect
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from shiftings.accounts.models import User
from shiftings.accounts.views.auth import UserReLoginView

OAUTH_TEST_SETTINGS = {
    'OAUTH_ENABLED': True,
    'OPENID_CONF_URL': 'https://example.invalid/.well-known/openid-configuration',
    'OAUTH_CLIENT_SCOPES': 'openid profile email',
    'OAUTH_USERNAME_CLAIM': 'preferred_username',
    'OAUTH_FIRST_NAME_CLAIM': 'given_name',
    'OAUTH_LAST_NAME_CLAIM': 'family_name',
    'OAUTH_GROUP_CLAIM': 'groups',
    'OAUTH_EMAIL_CLAIM': 'email',
    'OAUTH_ADMIN_GROUP': 'admin',
    'OAUTH_GROUP_IGNORE_REGEX': r'^ignore',
}


def _attach_session_and_messages(request) -> None:
    SessionMiddleware(lambda _request: None).process_request(request)
    request.session.save()
    MessageMiddleware(lambda _request: None).process_request(request)
    request.user = AnonymousUser()


class UserLoginViewTest(TestCase):
    fixtures = ['user']

    def test_renders_login_form_by_default_with_single_login_method(self) -> None:
        response = self.client.get(reverse('login'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/login_form.html')
        self.assertTrue(response.context['local_enabled'])
        self.assertFalse(response.context['ldap_enabled'])
        self.assertFalse(response.context['sso_enabled'])
        self.assertTrue(response.context['is_local'])

    @override_settings(OAUTH_ENABLED=True)
    def test_renders_login_multiple_and_method_override(self) -> None:
        multiple_response = self.client.get(reverse('login'))
        self.assertEqual(multiple_response.status_code, 200)
        self.assertTemplateUsed(multiple_response, 'accounts/login_multiple.html')

        method_response = self.client.get(reverse('login'), {'login_method': 'local'})
        self.assertEqual(method_response.status_code, 200)
        self.assertTemplateUsed(method_response, 'accounts/login_form.html')

    @override_settings(LOCAL_LOGIN_ENABLED=False, LDAP_ENABLED=True, OAUTH_ENABLED=False)
    def test_renders_login_form_when_only_ldap_is_enabled(self) -> None:
        response = self.client.get(reverse('login'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/login_form.html')
        self.assertFalse(response.context['local_enabled'])
        self.assertTrue(response.context['ldap_enabled'])
        self.assertFalse(response.context['sso_enabled'])

    @override_settings(LOCAL_LOGIN_ENABLED=False, LDAP_ENABLED=False, OAUTH_ENABLED=True)
    def test_renders_login_multiple_when_only_oauth_is_enabled(self) -> None:
        response = self.client.get(reverse('login'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/login_multiple.html')

    def test_post_ignores_sso_submit_when_oauth_disabled(self) -> None:
        response = self.client.post(reverse('login'), {'submit': 'sso_login'})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/login_form.html')

    def test_local_login_success_and_next_url_validation(self) -> None:
        valid_login = self.client.post(reverse('login'), {'username': 'carla', 'password': 'carla'})
        self.assertRedirects(valid_login, reverse('user_profile'), fetch_redirect_response=False)
        self.assertIn('_auth_user_id', self.client.session)

        already_logged_in = self.client.get(reverse('login'))
        self.assertRedirects(already_logged_in, reverse('user_profile'), fetch_redirect_response=False)
        self.client.logout()

        safe_next_url = reverse('overview_list')
        safe_redirect = self.client.post(
            f"{reverse('login')}?next={safe_next_url}",
            {'username': 'carla', 'password': 'carla'},
        )
        self.assertRedirects(safe_redirect, safe_next_url, fetch_redirect_response=False)
        self.client.logout()

        unsafe_redirect = self.client.post(
            f"{reverse('login')}?next=https://evil.example/",
            {'username': 'carla', 'password': 'carla'},
        )
        self.assertRedirects(unsafe_redirect, reverse('user_profile'), fetch_redirect_response=False)

    def test_local_login_rejects_wrong_password(self) -> None:
        response = self.client.post(reverse('login'), {'username': 'carla', 'password': 'wrong-password'})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/login_form.html')
        self.assertNotIn('_auth_user_id', self.client.session)


class AuthorizeSSOUserTest(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username='existing-user', password='secret')
        self.user.backend = 'django.contrib.auth.backends.ModelBackend'

    def _prepare_sso_request(self, method: str = 'get', path: str | None = None, query: dict[str, str] | None = None):
        module = importlib.reload(importlib.import_module('shiftings.accounts.views.auth'))
        self.addCleanup(importlib.reload, module)
        target_path = path or reverse('login')
        request = (
            self.factory.post(target_path, query or {})
            if method == 'post'
            else self.factory.get(target_path, query or {})
        )
        _attach_session_and_messages(request)
        return module, request

    @override_settings(**OAUTH_TEST_SETTINGS)
    def test_post_redirects_to_authorize_when_sso_login_is_requested(self) -> None:
        module, request = self._prepare_sso_request('post', query={'submit': 'sso_login'})
        request._dont_enforce_csrf_checks = True

        with (
            patch.object(module.UserLoginView, 'get_redirect_url', return_value='/calendar/'),
            patch.object(module, 'reverse', return_value='/user/auth/'),
            patch.object(
                module.oauth.shiftings, 'authorize_redirect', return_value=HttpResponseRedirect('/oauth/')
            ) as authorize_redirect,
        ):
            response = module.UserLoginView.as_view()(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/oauth/')
        authorize_redirect.assert_called_once()
        call_request, redirect_uri = authorize_redirect.call_args.args
        self.assertEqual(call_request.path, reverse('login'))
        self.assertEqual(redirect_uri, 'http://testserver/user/auth/?next=/calendar/')

    @override_settings(**OAUTH_TEST_SETTINGS)
    def test_authenticate_handles_invalid_token_responses(self) -> None:
        module, request = self._prepare_sso_request()

        with patch.object(
            module.oauth.shiftings, 'authorize_access_token', side_effect=JSONDecodeError('bad', 'doc', 0)
        ):
            self.assertIsNone(module.AuthorizeSSOUser().authenticate(request))

        with patch.object(module.oauth.shiftings, 'authorize_access_token', return_value={}):
            self.assertIsNone(module.AuthorizeSSOUser().authenticate(request))

    @override_settings(**OAUTH_TEST_SETTINGS)
    def test_authenticate_populates_new_and_updates_existing_user(self) -> None:
        module, request = self._prepare_sso_request()

        with patch.object(
            module.oauth.shiftings,
            'authorize_access_token',
            return_value={
                'userinfo': {
                    'preferred_username': 'oidc-user',
                    'given_name': 'OIDC Example',
                    'family_name': 'User',
                    'email': 'oidc@example.com',
                    'groups': ['admin', 'team-a', 'ignore-me'],
                }
            },
        ):
            user = module.AuthorizeSSOUser().authenticate(request)

        self.assertIsNotNone(user)
        assert user is not None
        user.refresh_from_db()
        self.assertEqual(user.first_name, 'OIDC')
        self.assertEqual(user.last_name, 'User')
        self.assertEqual(user.email, 'oidc@example.com')
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertEqual(set(user.groups.values_list('name', flat=True)), {'admin', 'team-a'})
        self.assertFalse(Group.objects.filter(name='ignore-me').exists())

        with patch.object(
            module.oauth.shiftings,
            'authorize_access_token',
            return_value={
                'userinfo': {
                    'preferred_username': 'oidc-user',
                    'given_name': 'Changed',
                    'family_name': 'Changed',
                    'email': 'updated@example.com',
                    'groups': ['team-a'],
                }
            },
        ):
            updated_user = module.AuthorizeSSOUser().authenticate(request)

        assert updated_user is not None
        updated_user.refresh_from_db()
        self.assertEqual(updated_user.pk, user.pk)
        self.assertEqual(updated_user.email, 'updated@example.com')
        self.assertFalse(updated_user.is_staff)
        self.assertFalse(updated_user.is_superuser)
        self.assertEqual(set(updated_user.groups.values_list('name', flat=True)), {'team-a'})

    @override_settings(**OAUTH_TEST_SETTINGS)
    def test_get_handles_login_unsafe_next_none_and_oauth_error(self) -> None:
        module, safe_req = self._prepare_sso_request(query={'next': '/calendar/'})
        with patch.object(module.AuthorizeSSOUser, 'authenticate', return_value=self.user):
            safe_resp = module.AuthorizeSSOUser.as_view()(safe_req)
        self.assertEqual(safe_resp.status_code, 302)
        self.assertEqual(safe_resp.url, '/calendar/')
        self.assertEqual(int(safe_req.session['_auth_user_id']), self.user.pk)

        _, unsafe_req = self._prepare_sso_request(query={'next': 'https://evil.example/'})
        with patch.object(module.AuthorizeSSOUser, 'authenticate', return_value=self.user):
            unsafe_resp = module.AuthorizeSSOUser.as_view()(unsafe_req)
        self.assertEqual(unsafe_resp.status_code, 302)
        self.assertEqual(unsafe_resp.url, str(settings.LOGIN_URL))
        self.assertTrue(any('not safe' in str(msg) for msg in get_messages(unsafe_req)))

        _, none_req = self._prepare_sso_request()
        with patch.object(module.AuthorizeSSOUser, 'authenticate', return_value=None):
            none_resp = module.AuthorizeSSOUser.as_view()(none_req)
        self.assertEqual(none_resp.url, str(settings.LOGIN_URL))
        self.assertEqual(len(list(get_messages(none_req))), 1)

        _, err_req = self._prepare_sso_request()
        with patch.object(module.AuthorizeSSOUser, 'authenticate', side_effect=OAuthError(error='boom')):
            err_resp = module.AuthorizeSSOUser.as_view()(err_req)
        self.assertEqual(err_resp.url, str(settings.LOGIN_URL))
        self.assertTrue(any('boom' in str(msg) for msg in get_messages(err_req)))


class UserLogoutAndLandingViewTest(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username='session-user', password='secret')

    def test_logout_clears_authenticated_session(self) -> None:
        self.client.force_login(self.user)
        self.assertIn('_auth_user_id', self.client.session)

        response = self.client.post(reverse('logout'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'accounts/logout.html')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_relogin_logs_out_authenticated_user(self) -> None:
        request = RequestFactory().get('/user/relogin/')
        _attach_session_and_messages(request)
        request.user = self.user
        request.session['_auth_user_id'] = str(self.user.pk)

        response = UserReLoginView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', request.session)

    def test_landing_page_redirects_by_auth_state(self) -> None:
        anon_response = self.client.get('/')
        self.assertRedirects(anon_response, reverse('login'), fetch_redirect_response=False)

        self.client.force_login(self.user)
        auth_response = self.client.get('/')
        self.assertRedirects(auth_response, reverse('overview_thismonth'), fetch_redirect_response=False)
