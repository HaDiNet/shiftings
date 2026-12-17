from tempfile import TemporaryDirectory

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import Http404, HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.views import View

from shiftings.accounts.models import User
from shiftings.organizations.models import Organization
from shiftings.utils.exceptions import Http403
from shiftings.utils.middlewares.http403 import Http403Middleware
from shiftings.utils.permissions import has_any_permission
from shiftings.utils.views.base import BaseMixin
from shiftings.utils.views.protected_content import serve_protected


class DummyBaseView(BaseMixin, View):
    raise_exception: bool = False

    def get(self, request, *args, **kwargs):
        return HttpResponse('ok')


class NoneHandlingBaseView(DummyBaseView):
    def _handle_no_permission(self):
        return None


class BaseMixinTest(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username='base-user', password='secret')

    def _request(self, path: str = '/', query: dict[str, str] | None = None, user: User | None = None):
        request = self.factory.get(path, data=query or {})
        SessionMiddleware(lambda _request: None).process_request(request)
        request.session.save()
        request.user = user or AnonymousUser()
        return request

    def _setup_view(self, view: BaseMixin, request, **kwargs):
        view.setup(request, **kwargs)
        view.request = request
        view.kwargs = kwargs
        return view

    def test_dispatch_saves_path_and_builds_breadcrumbs(self) -> None:
        empty_request = self._request('/current/', user=self.user)
        empty_view = self._setup_view(DummyBaseView(), empty_request)
        self.assertEqual(empty_view.get_breadcrumbs(), [])

        request = self._request('/saved-path/', {'page': '2'}, user=self.user)
        view = self._setup_view(DummyBaseView(), request)
        view.save_path_in_session = True
        view.title = 'Saved Title'

        response = view.dispatch(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.session['saved_path']['title'], 'Saved Title')
        self.assertEqual(request.session['saved_path']['path'], '/saved-path/')
        self.assertEqual(request.session['saved_path']['params']['page'], '2')

        follow_request = self._request('/next/', user=self.user)
        follow_request.session['saved_path'] = request.session['saved_path']
        follow_view = self._setup_view(DummyBaseView(), follow_request)
        follow_view.title = 'Current Page'

        context = follow_view.get_context_data(extra='value')
        self.assertEqual(context['title'], 'Current Page')
        self.assertEqual(context['breadcrumbs'][0][0], 'Saved Title')
        self.assertTrue(context['breadcrumbs'][0][1].startswith('/saved-path/?page='))
        self.assertIn('2', context['breadcrumbs'][0][1])
        self.assertEqual(context['breadcrumbs'][1], ('Current Page', None))
        self.assertEqual(context['extra'], 'value')

    def test_get_object_helpers_handle_cached_missing_and_unknown_pks(self) -> None:
        request = self._request('/object/', {'user_pk': str(self.user.pk)}, user=self.user)
        view = self._setup_view(DummyBaseView(), request, pk=self.user.pk)

        self.assertEqual(view._get_object(User, 'pk'), self.user)
        self.assertEqual(view._get_object_from_get(User, 'user_pk'), self.user)

        view.object = self.user
        self.assertEqual(view._get_object_from_pk(User, None), self.user)
        self.assertEqual(view._get_object_from_pk(User, -1), self.user)
        self.assertEqual(view._get_object_from_pk(User, self.user.pk), self.user)

        view.object = None
        with self.assertRaises(Http404):
            view._get_object_from_pk(User, None)
        with self.assertRaises(Http404):
            view._get_object_from_pk(User, 999999)

    def test_handle_no_permission_and_fail_paths(self) -> None:
        anon_req = self._request('/needs-login/', {'a': '1'})
        anon_view = self._setup_view(DummyBaseView(), anon_req)
        anon_resp = anon_view._handle_no_permission()
        assert anon_resp is not None
        self.assertEqual(anon_resp.status_code, 302)
        self.assertIn('next=', anon_resp.url)

        redir_req = self._request('/denied/', user=self.user)
        redir_view = self._setup_view(DummyBaseView(), redir_req)
        redir_view.redirect_url = '/fallback/'
        redir_resp = redir_view._handle_no_permission()
        assert redir_resp is not None
        self.assertEqual(redir_resp.url, '/fallback/')

        denied_view = self._setup_view(DummyBaseView(), self._request('/denied/', user=self.user))
        with self.assertRaises(Http403):
            denied_view._handle_no_permission()

        none_view = self._setup_view(NoneHandlingBaseView(), self._request('/denied/', user=self.user))
        none_view.fail_url = '/fail/'
        self.assertEqual(none_view.handle_no_permission().url, '/fail/')

        none_view.fail_url = None
        none_view.raise_exception = False
        self.assertEqual(none_view.fail.status_code, 404)

        none_view.raise_exception = True
        with self.assertRaises(PermissionDenied):
            _ = none_view.fail

    def test_success_url_validation_and_fallbacks(self) -> None:
        safe_post = self.factory.post('/submit/', {'success_url': '/from-post/'})
        safe_post.user = self.user
        view = self._setup_view(DummyBaseView(), safe_post)
        view.success_url = '/from-view/'
        self.assertEqual(view.success.url, '/from-post/')

        evil_post = self.factory.post('/submit/', {'success_url': 'https://evil.example/'})
        evil_post.user = self.user
        view.request = evil_post
        with self.assertRaises(Http403):
            _ = view.success

        empty_post = self.factory.post('/submit/', {})
        empty_post.user = self.user
        view.request = empty_post
        self.assertEqual(view.success.url, '/from-view/')

        view.success_url = None
        with self.assertRaises(ImproperlyConfigured):
            view.get_success_url()


class Http403MiddlewareAndHelpersTest(TestCase):
    fixtures = ['user', 'organization']

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.user = User.objects.get(username='jd')
        self.organization = Organization.objects.get(pk=1)

    def test_http403_middleware_process_exception(self) -> None:
        middleware = Http403Middleware(lambda _request: HttpResponse('ok'))
        request = self.factory.get('/')
        request.user = self.user

        self.assertIsNone(middleware.process_exception(request, ValueError('ignore')))

        resp_with_msg = middleware.process_exception(request, Http403('Custom reason'))
        self.assertEqual(resp_with_msg.status_code, 403)
        self.assertIn("You don't have the permission to do that!", resp_with_msg.content.decode())

        resp_empty = middleware.process_exception(request, Http403(''))
        self.assertEqual(resp_empty.status_code, 403)

    def test_has_any_permission_checks_sequence(self) -> None:
        self.assertTrue(
            has_any_permission(self.user, ['organizations.send_mail', 'organizations.edit_events'], self.organization)
        )
        self.assertFalse(
            has_any_permission(self.user, ['organizations.send_mail', 'organizations.admin'], self.organization)
        )

    def test_serve_protected_media_headers_and_auth(self) -> None:
        anon_req = self.factory.get('/media/protected/file.txt')
        anon_req.user = AnonymousUser()
        anon_resp = serve_protected(anon_req, 'protected/file.txt')
        self.assertEqual(anon_resp.status_code, 302)
        self.assertIn(str(reverse('login')), anon_resp.url)

        auth_req = self.factory.get('/media/protected/file.txt')
        auth_req.user = self.user

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, SERVE_MEDIA_SERVER='nginx'):
                nginx_resp = serve_protected(auth_req, 'protected/file.unknown')
            self.assertEqual(nginx_resp['Content-Type'], 'application/octet-stream')
            self.assertTrue(nginx_resp['X-Accel-Redirect'].endswith('/protected/file.unknown'))

            with override_settings(MEDIA_ROOT=media_root, SERVE_MEDIA_SERVER='apache2'):
                apache_resp = serve_protected(auth_req, 'protected/file.txt')
            self.assertEqual(apache_resp['Content-Type'], 'text/plain')
            self.assertTrue(apache_resp['X-SENDFILE'].endswith('/protected/file.txt'))

            with override_settings(MEDIA_ROOT=media_root, SERVE_MEDIA_SERVER=''):
                with self.assertRaises(Http404):
                    serve_protected(auth_req, 'protected/file.txt')
