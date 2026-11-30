"""The window that connects calibre to a Kobo, with the code the Kobo shows."""
import threading
import traceback

from calibre.constants import ismacos, iswindows
from qt.core import QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, Qt, QVBoxLayout, pyqtSignal

from . import client as c


def default_name():
    return 'calibre on ' + ('Windows' if iswindows else 'macOS' if ismacos else 'Linux')


class ConnectDialog(QDialog):
    """exec() is true once the Kobo allowed it and the session is saved: then self.session is it."""

    waiting = pyqtSignal(object)             # attempt
    finished_well = pyqtSignal(object, object)  # attempt, session
    failed = pyqtSignal(object, str)         # attempt, message

    def __init__(self, parent, store, web):
        QDialog.__init__(self, parent)
        self.store, self.web = store, web
        self.session = None
        self.attempt = None  # the running attempt's stop Event
        self.setWindowTitle('Connect a Kobo')
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        intro = QLabel('On the Kobo, open <b>More</b>, <b>NickelDrop</b>, then <b>Connect a browser or app</b>. '
                       'Type the code it shows here.')
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        self.code = QLineEdit(self)
        self.code.setPlaceholderText('K7QM-2XPA')
        form.addRow('&Code:', self.code)
        self.name = QLineEdit(default_name(), self)
        self.name.setMaxLength(80)
        self.name.setToolTip('What the Kobo calls calibre')
        form.addRow('&Name:', self.name)
        self.own = QCheckBox('My Kobo uses its &own relay', self)
        form.addRow(self.own)
        self.relay = QLineEdit(self)
        self.relay.setPlaceholderText('https://relay.example.com')
        self.relay.setEnabled(False)
        self.own.toggled.connect(self.relay.setEnabled)
        form.addRow('&Relay:', self.relay)

        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)  # may hold the relay's words
        self.message.setMinimumHeight(self.message.fontMetrics().height() * 3)
        layout.addWidget(self.message)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.go = self.buttons.addButton('C&onnect', QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setDefault(True)
        self.buttons.accepted.connect(self.start)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.waiting.connect(self.show_waiting)
        self.finished_well.connect(self.show_connected)
        self.failed.connect(self.show_failed)
        self.code.setFocus()

    def start(self):
        if self.attempt:
            return
        relay = None
        if self.own.isChecked():
            relay = c.relay_origin(self.relay.text())
            if not relay:
                self.message.setText("That isn't a relay address. It looks like https://relay.example.com, with no path.")
                return
        self.attempt = threading.Event()
        self.set_busy(True)
        self.message.setText('Connecting…')
        threading.Thread(target=self.work, daemon=True, name='NickelDropConnect', args=(
            self.attempt, relay, self.code.text(), self.name.text().strip() or default_name())).start()

    def work(self, stop, relay, code, name):  # in its own thread
        try:
            relays = [relay] if relay else c.official_relays(c.fetch_relays(self.web))
            session = c.request_connection(self.web, relays, code, name)
            client = c.Client(session, self.web)
            self.tell(self.waiting, stop)
            c.wait_for_kobo(client, stop=stop.is_set)
            if stop.is_set():  # cancelled just as the Kobo allowed it
                client.disconnect()
                return
            self.store.save(session)
            self.tell(self.finished_well, stop, session)
        except c.Cancelled:
            pass
        except c.NickelDropError as e:
            self.tell(self.failed, stop, str(e))
        except Exception as e:
            traceback.print_exc()
            self.tell(self.failed, stop, f"That didn't work: {e}")

    def tell(self, signal, stop, *args):
        if not stop.is_set():  # else the window is gone
            try:
                signal.emit(stop, *args)
            except RuntimeError:
                pass

    def set_busy(self, busy):
        for w in (self.code, self.name, self.own, self.go):
            w.setEnabled(not busy)
        self.relay.setEnabled(not busy and self.own.isChecked())

    def show_waiting(self, attempt):
        if attempt is self.attempt:
            self.message.setText('The Kobo is asking whether to allow it. Tap Allow there.')

    def show_connected(self, attempt, session):
        if attempt is self.attempt:
            self.attempt, self.session = None, session
            self.accept()

    def show_failed(self, attempt, message):
        if attempt is self.attempt:
            self.attempt = None
            self.set_busy(False)
            self.message.setText(message)
            self.code.setFocus()
            self.code.selectAll()

    def reject(self):
        # The relay drops a request nobody waits for after ten minutes.
        if self.attempt:
            self.attempt.set()
            self.attempt = None
        QDialog.reject(self)
