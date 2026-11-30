"""The Sent window: what calibre sent to a Kobo, and what became of it."""
import threading
import time
import traceback

from qt.core import (
    QAbstractItemView, QApplication, QColor, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QLabel, Qt, QTableWidget,
    QTableWidgetItem, QTimer, QVBoxLayout, pyqtSignal,
)

from . import client as c
from .send import megabytes
from .words import ago, item_status, labels, plain

# As on the website: often at first, then now and then, then only when asked.
FAST_MS, FAST_FOR = 20_000, 5 * 60
SLOW_MS, SLOW_FOR = 2 * 60_000, 60 * 60

COLOURS = {'ok': ('#1b7a3d', '#7ddc9c'), 'warn': ('#96600a', '#f0c060'), 'bad': ('#b3261e', '#ff9a90')}


class SentDialog(QDialog):
    """One window, hidden and shown again. `action` is the plugin's."""

    loaded = pyqtSignal(object, object, object, object)  # turn, items, limits, message

    def __init__(self, action):
        QDialog.__init__(self, action.gui)
        self.action = action
        self.session = None
        self.items, self.limits, self.known = [], {}, False
        self.turn = None      # the load that's running; answers to older ones are dropped
        self.used = 0         # when the person last did something here
        self.setWindowTitle('Sent to Kobo')
        self.resize(760, 420)

        layout = QVBoxLayout(self)
        self.which = QComboBox(self)
        self.which.currentIndexChanged.connect(self.chosen)
        layout.addWidget(self.which)
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(['Name', 'Size', 'Sent', 'Status'])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self.show_buttons)
        layout.addWidget(self.table)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)  # may hold the relay's words
        layout.addWidget(self.message)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.remove = self.buttons.addButton('&Remove', QDialogButtonBox.ButtonRole.ActionRole)
        self.remove.setToolTip('Take the selected things back from the relay, or off this list. Books stay in calibre.')
        self.refresh_button = self.buttons.addButton('Re&fresh', QDialogButtonBox.ButtonRole.ActionRole)
        for b in (self.remove, self.refresh_button):
            b.setAutoDefault(False)
        self.remove.clicked.connect(self.remove_selected)
        self.refresh_button.clicked.connect(self.person_refresh)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.loaded.connect(self.show_loaded)
        action.kobos_changed.connect(self.kobos_changed)

    # ---------------------------------------------------------------- which Kobo

    def open(self, session):
        self.fill_kobos(session)
        self.show()
        self.raise_()
        self.activateWindow()
        self.person_refresh()

    def fill_kobos(self, session):
        sessions = sorted(self.action.sessions(), key=lambda s: s.created)
        names = labels(sessions)
        self.which.blockSignals(True)
        self.which.clear()
        for s in sessions:
            name = names[s.session_id]
            self.which.addItem(name[:1].upper() + name[1:], s)
        n = next((i for i, s in enumerate(sessions) if session and s.session_id == session.session_id), 0)
        self.which.setCurrentIndex(n if sessions else -1)
        self.which.blockSignals(False)
        self.which.setVisible(len(sessions) > 1)
        self.use(sessions[n] if sessions else None)

    def kobos_changed(self):
        if self.isVisible():
            before = self.session and self.session.session_id
            self.fill_kobos(self.session)
            if before != (self.session and self.session.session_id):
                self.person_refresh()

    def chosen(self, n):
        self.use(self.which.itemData(n))
        self.person_refresh()

    def use(self, session):
        if not session or not self.session or session.session_id != self.session.session_id:
            self.items, self.limits, self.known, self.turn = [], {}, False, None
        self.session = session
        self.show_items()

    # ---------------------------------------------------------------- loading

    def person_refresh(self, *args):
        self.used = time.monotonic()
        self.refresh()

    def sent_something(self, session):
        """A send job ended."""
        if self.isVisible() and self.session and self.session.session_id == session.session_id:
            self.person_refresh()

    def refresh(self, remove=()):
        self.timer.stop()
        if not self.session:
            self.message.setText('No Kobo is connected.')
            return
        if not self.known:
            self.message.setText('Loading…')
        self.turn = object()
        threading.Thread(target=self.work, daemon=True, name='NickelDropSent',
                         args=(self.turn, self.session, self.limits if self.known else None, list(remove))).start()

    def work(self, turn, session, limits, remove):  # in its own thread
        items, message = None, ''
        try:
            self.action.store.follow_moves(self.action.web, session)
            client = c.Client(session, self.action.web)
            for item in remove:
                try:
                    client.remove(item)
                except c.NotConnected:
                    raise
                except c.RelayError as e:
                    if e.status == 409:  # the Kobo was quicker
                        message = str(e)
                    elif e.status != 404:
                        raise
            if limits is None:
                client.status()  # its name, if it changed
                self.action.store.update(session)
                limits = client.limits()
            items = client.sent()
        except c.NotConnected as e:
            message = f'{e} To use it again, connect it with a new code.'
        except c.NickelDropError as e:
            message = str(e)
        except Exception as e:
            traceback.print_exc()
            message = f"That didn't work: {e}"
        try:
            self.loaded.emit(turn, items, limits, message)
        except RuntimeError:
            pass  # calibre is closing

    def show_loaded(self, turn, items, limits, message):
        if turn is not self.turn:
            return
        self.turn = None
        if items is not None:
            self.items, self.limits, self.known = items[::-1], limits, True
            self.show_items()
        self.message.setText(message or self.count())
        quiet = time.monotonic() - self.used
        if self.isVisible() and quiet < SLOW_FOR:
            self.timer.start(FAST_MS if quiet < FAST_FOR else SLOW_MS)

    def count(self):
        if not self.items:
            return 'Nothing sent in the last days. What arrived is listed for a week.'
        return f"{sum(i.get('state') == 'received' for i in self.items)} of {len(self.items)} on your Kobo"

    # ---------------------------------------------------------------- the list

    def show_items(self):
        now, sending = time.time() * 1000, self.session and self.action.is_sending(self.session)
        dark = getattr(QApplication.instance(), 'is_dark_theme', False)
        selected = {self.item_id(r) for r in self.rows()}
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            text, colour, more, removable = item_status(item, now, self.limits, sending)
            size, added = item.get('size'), item.get('added')
            cells = [str(item.get('name') or ''), megabytes(size) if isinstance(size, (int, float)) and item.get('kind') == 'file' else '',
                     ago(added, now) if isinstance(added, (int, float)) else '', text]
            for col, value in enumerate(cells):
                cell = QTableWidgetItem(value)
                cell.setToolTip(plain(value if col == 0 else more if col == 3 else '') if col in (0, 3) else '')
                if col == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, (item.get('id'), removable))
                if col == 3 and colour:
                    cell.setForeground(QColor(COLOURS[colour][bool(dark)]))
                self.table.setItem(row, col, cell)
        for row in range(len(self.items)):
            if self.item_id(row) in selected:
                for col in range(4):
                    self.table.item(row, col).setSelected(True)
        self.table.blockSignals(False)
        self.show_buttons()

    def rows(self):
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def item_id(self, row):
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)[0]

    def removable(self):
        data = (self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in self.rows())
        return [i for i, can in data if can and type(i) is int]

    def show_buttons(self):
        self.remove.setEnabled(bool(self.removable()))

    def remove_selected(self, *args):
        ids = self.removable()
        if ids:
            self.used = time.monotonic()
            self.message.setText('Removing…')
            self.remove.setEnabled(False)
            self.refresh(ids)

    def hideEvent(self, ev):
        self.timer.stop()
        QDialog.hideEvent(self, ev)
