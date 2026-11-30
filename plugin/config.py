"""The plugin's settings, and the widget calibre shows for them."""
from calibre.gui2 import error_dialog
from calibre.utils.config import JSONConfig
from qt.core import (
    QAbstractItemView, QCheckBox, QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, Qt, QVBoxLayout, QWidget,
)

from . import settings
from .client import host_of
from .words import labels, plain

prefs = JSONConfig('plugins/NickelDrop')
prefs.defaults.update(settings.DEFAULTS)


class ConfigWidget(QWidget):
    """`action` is None if the plugin isn't running yet (calibre has to be restarted first)."""

    def __init__(self, action=None):
        QWidget.__init__(self)
        self.action = action
        self.default = None  # the device id of the Kobo chosen here
        layout = QVBoxLayout(self)

        if action:
            box = QGroupBox('Kobos', self)
            layout.addWidget(box)
            h = QHBoxLayout(box)
            self.kobos = QListWidget(box)
            self.kobos.setMaximumHeight(110)
            self.kobos.currentRowChanged.connect(self.show_buttons)
            h.addWidget(self.kobos)
            v = QVBoxLayout()
            h.addLayout(v)
            self.make_default = self.button(v, 'Use as &default', self.default_chosen)
            self.make_default.setToolTip('The Send to Kobo button and its shortcut send to this one')
            self.disconnect_button = self.button(v, '&Disconnect…', self.disconnect_chosen)
            v.addStretch()
            action.kobos_changed.connect(self.fill_kobos)
            self.default = getattr(settings.default_kobo(prefs, action.sessions()), 'device_id', None)
            self.fill_kobos()

        box = QGroupBox('Books', self)
        layout.addWidget(box)
        v = QVBoxLayout(box)
        self.kepub = QCheckBox('Send &EPUB books as KEPUB, the Kobo’s own format', box)
        self.kepub.setChecked(settings.kepub(prefs))
        v.addWidget(self.kepub)
        v.addWidget(QLabel('If a book has several formats, the first one ticked here is sent:', box))
        h = QHBoxLayout()
        v.addLayout(h)
        self.formats = QListWidget(box)
        self.formats.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        off = settings.formats_off(prefs)
        for f in settings.all_formats(prefs):
            item = QListWidgetItem(f, self.formats)
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsDropEnabled)
            item.setCheckState(Qt.CheckState.Unchecked if f in off else Qt.CheckState.Checked)
        self.formats.setCurrentRow(0)
        h.addWidget(self.formats)
        v = QVBoxLayout()
        h.addLayout(v)
        self.up = self.button(v, 'Move &up', lambda: self.move_format(-1))
        self.down = self.button(v, 'Move do&wn', lambda: self.move_format(1))
        v.addStretch()

    def button(self, layout, text, func):
        b = QPushButton(text, self)
        b.setAutoDefault(False)
        b.clicked.connect(lambda *args: func())
        layout.addWidget(b)
        return b

    # ---------------------------------------------------------------- Kobos

    def fill_kobos(self):
        row = self.kobos.currentRow()
        sessions = sorted(self.action.sessions(), key=lambda s: s.created)
        names = labels(sessions)
        if sessions and self.default not in {s.device_id for s in sessions}:
            self.default = settings.default_kobo(prefs, sessions).device_id
        self.kobos.clear()
        for s in sessions:
            text = names[s.session_id]
            item = QListWidgetItem(text[:1].upper() + text[1:] + (' (default)' if len(sessions) > 1 and s.device_id == self.default else ''), self.kobos)
            item.setToolTip(plain(f'Relay: {host_of(s.relay)}'))
            item.setData(Qt.ItemDataRole.UserRole, s)
        self.kobos.setCurrentRow(min(max(row, 0), len(sessions) - 1))
        self.show_buttons()

    def chosen(self):
        item = self.kobos.currentItem()
        return item and item.data(Qt.ItemDataRole.UserRole)

    def show_buttons(self, *args):
        s = self.chosen()
        self.make_default.setEnabled(bool(s) and s.device_id != self.default)
        self.disconnect_button.setEnabled(bool(s))

    def default_chosen(self):
        s = self.chosen()
        if s:
            self.default = s.device_id
            self.fill_kobos()

    def disconnect_chosen(self):
        s = self.chosen()
        if s:
            self.action.disconnect_kobo(s)

    # ---------------------------------------------------------------- formats

    def move_format(self, by):
        row = self.formats.currentRow()
        if row >= 0 and 0 <= row + by < self.formats.count():
            self.formats.insertItem(row + by, self.formats.takeItem(row))
            self.formats.setCurrentRow(row + by)

    def chosen_formats(self):
        """(the order, the ones that are off)"""
        items = [self.formats.item(n) for n in range(self.formats.count())]
        return [i.text() for i in items], [i.text() for i in items if i.checkState() != Qt.CheckState.Checked]

    # ---------------------------------------------------------------- calibre calls these

    def validate(self):
        order, off = self.chosen_formats()
        if len(off) < len(order):
            return True
        error_dialog(self, 'NickelDrop', 'Tick at least one format.', show=True)
        return False

    def save(self):
        order, off = self.chosen_formats()
        with prefs:
            prefs['kepub'] = self.kepub.isChecked()
            prefs['order'], prefs['off'] = order, off
            if self.default:
                prefs['default_kobo'] = self.default
        if self.action:
            self.action.kobos_changed.emit()
