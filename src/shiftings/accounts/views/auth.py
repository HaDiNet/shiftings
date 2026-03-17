from __future__ import annotations

import re
from json import JSONDecodeError
from typing import Any, Optional

from authlib.integrations.base_client import OAuthError
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import REDIRECT_FIELD_NAME
from django.contrib.auth import login as login_user
from django.contrib.auth import logout
from django.contrib.auth.models import AbstractUser, Group
from django.contrib.auth.views import LoginView, LogoutView, UserModel
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.generic import RedirectView

from shiftings.accounts.models import User


class UserLoginView(LoginView):
    redirect_authenticated_user = True
    title = _('Login')

    @property
    def valid_login_methods(self) -> list[str]:
        result = []
        if settings.LOCAL_LOGIN_ENABLED:
            result.append('local')
        if settings.LDAP_ENABLED:
            result.append('ldap')
        if settings.OAUTH_ENABLED:
            result.append('oauth')
        return result

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context.update(
            {
                'local_enabled': settings.LOCAL_LOGIN_ENABLED,
                'ldap_enabled': settings.LDAP_ENABLED,
                'sso_enabled': settings.OAUTH_ENABLED,
                'sso_name': settings.OAUTH_NAME,
                'is_local': self.request.GET.get('login_method', 'local') == 'local',
            }
        )
        return context

    def post(self, request: HttpRequest, *args: str, **kwargs: Any) -> HttpResponse:
        if settings.OAUTH_ENABLED and self.request.POST.get('submit', '') == 'sso_login':
            redirect_to = self.get_redirect_url()
            redirect_uri = request.build_absolute_uri(reverse('auth'))
            redirect_uri += f'?{REDIRECT_FIELD_NAME}={redirect_to}'
            # oauth is defined at module level whenever OAUTH_ENABLED is set
            return oauth.shiftings.authorize_redirect(  # pylint: disable=possibly-used-before-assignment
                request, redirect_uri
            )
        return super().post(request, *args, **kwargs)

    def get_template_names(self) -> list[str]:
        if self.request.GET.get('login_method') or (
            len(valid_login_methods := self.valid_login_methods) == 1 and 'oauth' not in valid_login_methods
        ):
            return ['accounts/login_form.html']
        return ['accounts/login_multiple.html']


if settings.OAUTH_ENABLED:
    oauth = OAuth()
    oauth.register(
        name='shiftings',
        server_metadata_url=settings.OPENID_CONF_URL,
        client_kwargs={
            'scope': settings.OAUTH_CLIENT_SCOPES,
        },
    )

    class AuthorizeSSOUser(RedirectView):
        def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            try:
                user = self.authenticate(request)
                if user is None:
                    messages.error(request, _('Error while creating the user instance!'))
                    return HttpResponseRedirect(settings.LOGIN_URL)

                redirect_to = request.GET.get(REDIRECT_FIELD_NAME)
                if redirect_to and not url_has_allowed_host_and_scheme(
                    url=redirect_to,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    messages.error(request, _('The redirect url is not safe!'))
                    return HttpResponseRedirect(settings.LOGIN_URL)

                login_user(self.request, user)
                messages.success(request, _('Successfully logged in!'))
                return HttpResponseRedirect(redirect_to or settings.LOGIN_REDIRECT_URL)
            except OAuthError as e:
                messages.error(
                    request, _('Error while trying to authenticate with sso! %(message)s') % {'message': str(e)}
                )
                return HttpResponseRedirect(settings.LOGIN_URL)

        def authenticate(self, request: HttpRequest) -> Optional[AbstractUser]:
            try:
                token = oauth.shiftings.authorize_access_token(request)
                if 'userinfo' in token:
                    return self._populate_user(token['userinfo'])
            except JSONDecodeError:
                pass
            return None

        @staticmethod
        def _populate_user(user_data: dict[str, Any]) -> AbstractUser:
            username = user_data.get(settings.OAUTH_USERNAME_CLAIM, '')
            groups: list[str] = user_data.get(settings.OAUTH_GROUP_CLAIM, [])
            for group in groups:
                if re.match(settings.OAUTH_GROUP_IGNORE_REGEX, group) is None:
                    Group.objects.get_or_create(name=group)
            try:
                user: AbstractUser = User.objects.get_by_natural_key(username)
            except UserModel.DoesNotExist:
                user = User.objects.create(username=username)
                user.set_unusable_password()
                # ignore secondary names
                user.first_name = user_data.get(settings.OAUTH_FIRST_NAME_CLAIM, '').split(' ')[0]
                user.last_name = user_data.get(settings.OAUTH_LAST_NAME_CLAIM, '')
            user.email = user_data.get(settings.OAUTH_EMAIL_CLAIM, '')
            user.groups.set(Group.objects.filter(name__in=groups))

            user.is_superuser = settings.OAUTH_ADMIN_GROUP in groups
            user.is_staff = settings.OAUTH_ADMIN_GROUP in groups
            user.backend = 'django.contrib.auth.backends.ModelBackend'
            user.save()
            return user


class UserLogoutView(LogoutView):
    template_name = 'accounts/logout.html'
    title = _('Logout')


class UserReLoginView(LoginView):
    @method_decorator(never_cache)
    def dispatch(self, request, *args, **kwargs):
        logout(request)
        return super().dispatch(request, *args, **kwargs)
