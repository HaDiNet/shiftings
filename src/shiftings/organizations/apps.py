from django.apps import AppConfig


class OrganizationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'shiftings.organizations'

    def ready(self):
        from . import signals  # noqa: F401  # pylint: disable=unused-import
