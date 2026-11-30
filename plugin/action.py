"""The Send to Kobo button and its menu."""
import os
from functools import partial

from calibre.constants import config_dir
from calibre.gui2 import error_dialog, info_dialog, question_dialog
from calibre.gui2.actions import InterfaceAction
from calibre.gui2.threaded_jobs import ThreadedJob
from qt.core import QApplication, QIcon, pyqtSignal

from . import client as c
from . import settings
from .books import find_book, prepare
from .config import prefs
from .connect import ConnectDialog
from .device_menu import DeviceMenu
from .send import send_books, summary
from .sent import SentDialog
from .store import Store
from .words import labels, plain

MESSAGE_MS = 8000


class NickelDropAction(InterfaceAction):
    kobos_changed = pyqtSignal()

    name = 'NickelDrop'
    action_spec = ('Send to Kobo', 'send.png', 'Send the selected books to a Kobo over Wi-Fi', ())
    action_type = 'current'
    action_add_menu = True
    dont_add_to = frozenset(['context-menu-device'])

    def genesis(self):
        self.store = Store(os.path.join(config_dir, 'plugins', 'nickeldrop-sessions.json'))
        self.web = c.Http()
        self.sent_window = None
        self.jobs = []  # (session id, job)
        icon = get_icons('images/icon.png', 'NickelDrop')  # noqa: F821 (calibre puts it there)
        self.icon = QIcon.ic('send.png') if icon.isNull() else icon
        self.qaction.setIcon(self.icon)
        self.menuless_qaction.setIcon(self.icon)
        self.qaction.triggered.connect(self.send_selected)
        self.menu = self.qaction.menu()
        self.menu.aboutToShow.connect(self.fill_menu)
        self.fill_menu()

    def initialization_complete(self):
        self.device_menu = DeviceMenu(self.gui, self.device_menu_targets, self.icon)

    def location_selected(self, loc):
        self.qaction.setEnabled(loc == 'library')
        self.menuless_qaction.setEnabled(loc == 'library')

    def fill_menu(self):
        self.menu.clear()
        sessions = self.sessions()
        self.menu.addAction(self.menuless_qaction)
        if len(sessions) > 1:
            for n, (s, name) in enumerate(self.default_first(sessions)):
                text = f'Send to {name}' + ('' if n else ' (default)')
                self.menu.addAction(text.replace('&', '&&')).triggered.connect(partial(self.send_selected_to, s))
        self.menu.addSeparator()
        if sessions:
            self.menu.addAction('Sent…').triggered.connect(self.show_sent)
        self.menu.addAction('Connect a Kobo…').triggered.connect(self.connect_kobo)
        self.menu.addAction('Settings…').triggered.connect(self.show_settings)

    def default_first(self, sessions):
        """[(session, name)]"""
        default, names = settings.default_kobo(prefs, sessions), labels(sessions)
        return [(s, names[s.session_id]) for s in sorted(sessions, key=lambda s: s is not default)]

    def device_menu_targets(self):
        return [(f'Send to {name} via NickelDrop', partial(self.send_selected_to, s))
                for s, name in self.default_first(self.sessions())]

    def show_sent(self, *args):
        if self.sent_window is None:
            self.sent_window = SentDialog(self)
        self.sent_window.open(settings.default_kobo(prefs, self.sessions()))

    def show_settings(self, *args):
        self.interface_action_base_plugin.do_user_config(self.gui)

    def window(self):
        return QApplication.activeModalWidget() or self.gui

    def sessions(self):
        try:
            return self.store.list()
        except OSError as e:
            error_dialog(self.window(), 'NickelDrop', plain(f"The list of connected Kobos can't be read: {e}"), show=True)
            return []

    def name_of(self, session):
        return labels(self.sessions()).get(session.session_id, session.title)

    def forget(self, session):
        try:
            self.store.forget(session)
        except OSError as e:
            error_dialog(self.window(), 'NickelDrop', plain(f"The list of connected Kobos can't be saved: {e}"), show=True)
            return False
        self.kobos_changed.emit()
        return True

    def is_sending(self, session):
        self.jobs = [(s, job) for s, job in self.jobs if not job.is_finished]
        return any(s == session.session_id for s, _ in self.jobs)

    # ---------------------------------------------------------------- connecting

    def connect_kobo(self, *args):
        """The new session, or None."""
        d = ConnectDialog(self.gui, self.store, self.web)
        ok = d.exec()
        d.deleteLater()
        if not ok:
            return None
        # Else connecting a second one, or the first one again, could change where the button sends.
        prefs['default_kobo'] = (settings.default_kobo(prefs, self.sessions()) or d.session).device_id
        self.kobos_changed.emit()
        self.gui.status_bar.show_message(f'Connected to {self.name_of(d.session)}', MESSAGE_MS)
        return d.session

    def disconnect_kobo(self, session, *args):
        name = self.name_of(session)
        if not question_dialog(self.window(), 'NickelDrop', plain(
                f'Disconnect calibre from {name}? Connecting again needs a new code from the Kobo.')):
            return
        job = ThreadedJob('nickeldrop_disconnect', f'Disconnect from {name}', disconnect,
                          (self.store, self.web, session), {}, self.Dispatcher(partial(self.disconnected, session, name)))
        self.gui.job_manager.run_threaded_job(job)

    def disconnected(self, session, name, job):
        if job.killed:
            return
        if job.failed:
            if not question_dialog(self.window(), 'NickelDrop', plain(
                    f"The relay couldn't be told: {job.exception} Forget the Kobo here anyway? "
                    'Calibre then stays on the Kobo’s list until it’s removed there.'), default_yes=False):
                return
        if self.forget(session):
            self.gui.status_bar.show_message(f'Disconnected from {name}', MESSAGE_MS)

    # ---------------------------------------------------------------- sending

    def send_selected(self, *args):
        self.send_selected_to(None)

    def send_selected_to(self, session, *args):
        """None: the default Kobo."""
        ids = self.gui.library_view.get_selected_ids()
        if not ids:
            info_dialog(self.gui, 'NickelDrop', 'Select the books to send first.', show=True)
            return
        # Before the connect window: the selection, and even the library, could change behind it.
        db = self.gui.current_db.new_api
        books = [find_book(db, i, settings.formats(prefs)) for i in ids]
        session = session or settings.default_kobo(prefs, self.sessions()) or self.connect_kobo()
        if session:
            self.send(session, db, books)

    def send(self, session, db, books, again=False):
        name = self.name_of(session)
        what = books[0].title if len(books) == 1 else f'{len(books)} books'
        job = ThreadedJob('nickeldrop_send', f'Send {what} to {name}', send_job,
                          (self.store, self.web, session, books, partial(prepare, db, kepub=settings.kepub(prefs)), again), {},
                          self.Dispatcher(partial(self.sent, session, db, books, again)))
        self.jobs.append((session.session_id, job))
        self.gui.job_manager.run_threaded_job(job)
        self.gui.status_bar.show_message(f'Sending {what} to {name}…', MESSAGE_MS)

    def sent(self, session, db, books, again, job):
        if self.sent_window:
            self.sent_window.sent_something(session)
        result = job.result
        if job.killed:
            self.gui.status_bar.show_message('Cancelled. The Sent window shows what had gone out.', MESSAGE_MS)
            return
        if result is None:
            if job.failed:
                error_dialog(self.gui, 'NickelDrop', plain(f'Sending failed: {job.exception}'), show=True)
            return
        name = self.name_of(session)
        line = summary(result, name)
        self.gui.status_bar.show_message(line, MESSAGE_MS)
        if result.failed:
            if self.show_failed(session, result, line):
                self.send(session, db, result.retry, again)
                return
        if result.already and not result.disconnected:
            n = len(result.already)
            if question_dialog(self.gui, 'NickelDrop', plain(
                    (f'“{result.already[0].title}” is' if n == 1 else f'{n} books are') +
                    f' already waiting for {name}. Send {"it" if n == 1 else "them"} again?'),
                    det_msg=plain('\n\n'.join(b.title for b in result.already)), default_yes=False):
                self.send(session, db, result.already, again=True)

    def show_failed(self, session, result, line):
        """True if the person wants to try again."""
        n = len(result.failed)
        why = result.failed[0][1] if len({w for _, w in result.failed}) == 1 or n == 1 else result.failed[0][1] + ' See the details.'
        msg = f"{'1 book wasn’t' if n == 1 else f'{n} books weren’t'} sent. {why}"
        if result.sent:
            msg = f'{line}\n\n{msg}'
        details = plain('\n\n'.join(f'{title}: {w}' for title, w in result.failed))
        if result.disconnected:
            if question_dialog(self.gui, 'NickelDrop', plain(msg + '\n\nForget this Kobo here, so calibre can be connected again?'), det_msg=details):
                self.forget(session)
            return False
        if result.retry:
            return question_dialog(self.gui, 'NickelDrop', plain(msg + '\n\nTry again?'), det_msg=details)
        error_dialog(self.gui, 'NickelDrop', plain(msg), det_msg=details, show=True)
        return False


# These run in a job's thread.

def send_job(store, web, session, books, prepare, again, *, abort, log, notifications):
    tidy(store.follow_moves, log, web, session)
    result = send_books(c.Client(session, web), books, prepare, again, abort=abort, log=log, notifications=notifications)
    tidy(store.update, log, session)
    return result


def tidy(func, log, *args):
    """A list that can't be saved is no reason not to send."""
    try:
        func(*args)
    except OSError as e:
        log(f"The list of connected Kobos can't be saved: {e}")


def disconnect(store, web, session, abort=None, log=None, notifications=None):
    tidy(store.follow_moves, log, web, session)
    c.Client(session, web).disconnect()
