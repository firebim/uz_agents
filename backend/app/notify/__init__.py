"""Bot and alert sending (spec 030).

Alerts leave the system only through a :class:`~app.notify.notifier.Notifier`
(REQ-000-29, constitution 8): ``TelegramDM`` (default), ``TelegramChannel`` or
``LogNotifier``, chosen by ``NOTIFIER_MODE`` alone (REQ-030-10). Claiming, recording and the
run report are in :mod:`app.notify.dispatch`; the bot token is used only by
:class:`~app.notify.notifier.TelegramBotApi`.
"""
