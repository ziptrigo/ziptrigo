from django.apps import AppConfig


class FeedbackConfig(AppConfig):
    name = 'apps.feedback'
    label = 'feedback'

    def ready(self):
        # "Download your data" (issue #416): what the user sent.
        from . import account_export

        account_export.register()
