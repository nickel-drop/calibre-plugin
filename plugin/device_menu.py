"""The connected Kobos at the top of calibre's own Send to device menu. calibre has no interface for that,
so every way this can fail only means the lines aren't there."""
import traceback
from functools import partial

from qt.core import QMenu


class DeviceMenu:
    """targets(): [(text, function to send the selected books)]"""

    def __init__(self, gui, targets, icon):
        self.gui, self.targets, self.icon = gui, targets, icon
        self.menu = None
        self.added = []
        try:
            # calibre makes a new menu now and then: setMenu() emits changed.
            gui.iactions['Send To Device'].qaction.changed.connect(self.attach)
        except Exception:
            traceback.print_exc()
            return
        self.attach()

    def attach(self):
        try:
            menu = self.gui.iactions['Send To Device'].qaction.menu()
            if menu is None or menu is self.menu:
                return
            self.menu, self.added = menu, []  # what was added to the old one goes with it
            menu.aboutToShow.connect(partial(self.fill, menu))
        except Exception:
            traceback.print_exc()

    def fill(self, menu):
        try:
            if menu is not self.menu:
                return
            for a in self.added:
                menu.removeAction(a)
                a.deleteLater()
            self.added = []
            first = next(iter(QMenu.actions(menu)), None)  # calibre's menu has an `actions` of its own
            for text, send in self.targets():
                a = menu.addAction(self.icon, text.replace('&', '&&'))
                self.added.append(a)
                menu.insertAction(first, a)
                a.triggered.connect(partial(send))
            if self.added and first is not None:
                self.added.append(menu.insertSeparator(first))
        except Exception:
            traceback.print_exc()
