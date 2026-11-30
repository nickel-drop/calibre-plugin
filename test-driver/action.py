import json
import os
import threading
import time
import traceback

from calibre.gui2.actions import InterfaceAction
from qt.core import QApplication, QDialogButtonBox, QIcon, QMenu, Qt, QTimer

RUN = json.loads(os.environ['ND_TEST_RUN'])


class DriverAction(InterfaceAction):
    name = 'NickelDrop test driver'
    action_spec = ('Driver', None, None, None)

    def initialization_complete(self):
        self.out = {}
        self.steps = self.run()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        self.timer.start(150)

    def step(self):
        try:
            next(self.steps)
            return
        except StopIteration:
            pass
        except Exception:
            self.out['error'] = traceback.format_exc()
        self.timer.stop()
        with open(os.path.join(RUN['folder'], 'out.json'), 'w', encoding='utf-8') as f:
            json.dump(self.out, f)
        if 'error' in self.out:
            for w in QApplication.topLevelWidgets():  # else a modal one holds up quitting
                if w is not self.gui and w.isVisible() and hasattr(w, 'reject'):
                    w.reject()
        self.gui.quit()

    def window(self, kind, seconds=40):
        """Waits for a window of this class to show."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            for w in QApplication.topLevelWidgets():
                if type(w).__name__ == kind and w.isVisible():
                    return w
            yield
        raise AssertionError(f'No {kind} came up')

    def wait(self, test, what, seconds=40):
        until = time.monotonic() + seconds
        while not test():
            if time.monotonic() > until:
                raise AssertionError('Waited in vain: ' + what)
            yield

    def window_with(self, kind):
        until = time.monotonic() + 40
        while time.monotonic() < until:
            for w in QApplication.allWidgets():
                if type(w).__name__ == kind and w.isVisible():
                    return w
            yield
        raise AssertionError(f'No {kind} came up')

    def grab(self, w, name):
        w.grab().save(os.path.join(RUN['folder'], name + '.png'))

    def message(self, name):
        w = yield from self.window('MessageBox')
        self.grab(w, name)
        self.out[name] = [w.msg.text(), w.det_msg.toPlainText()]
        return w

    def need(self, ok, what):  # calibre's Python skips assert
        if not ok:
            raise AssertionError(what)

    def later(self, func):  # so that a modal window doesn't hold up the steps
        QTimer.singleShot(0, func)

    def run(self):
        gui = self.gui
        nd = gui.iactions['NickelDrop']
        for _ in range(10):
            yield
        self.need(not gui.device_manager.is_device_present, 'a device is connected')
        from calibre_plugins.nickeldrop.books import find_book
        self.out['icon'] = nd.qaction.icon().pixmap(64).toImage() != QIcon.ic('send.png').pixmap(64).toImage()
        shown = []
        show = gui.status_bar.show_message
        gui.status_bar.show_message = lambda msg, *a, **k: (shown.append(msg), show(msg, *a, **k))
        self.out['status_bar'] = shown
        text = nd.qaction.text()
        self.out['on_toolbar'] = any(a.text() == text for bar in gui.bars_manager.bars for a in bar.actions())
        self.out['in_context_menu'] = any(a.text() == text for a in gui.library_view.context_menu.actions())
        gui.library_view.selectAll()
        yield
        self.grab(gui, 'main')

        # calibre's own Send to device menu: nothing in it yet.
        def device_menu():
            menu = gui.iactions['Send To Device'].qaction.menu()
            menu.aboutToShow.emit()
            menu.aboutToShow.emit()  # must not add things twice
            return [a for a in QMenu.actions(menu)]

        def ours():
            return [a.text() for a in device_menu() if 'NickelDrop' in a.text()]
        self.out['device_menu_none'] = ours()
        plain_count = len(device_menu())

        # Nothing is connected: the button opens the connect window.
        self.later(nd.qaction.trigger)
        d = yield from self.window('ConnectDialog')
        self.grab(d, 'connect')
        d.own.setChecked(True)
        d.relay.setText('http://example.com')
        d.code.setText(RUN['code'])
        d.go.click()
        self.out['bad_relay'] = d.message.text()
        d.relay.setText(RUN['relay'])
        d.code.setText('AAAA-AAAA')
        d.go.click()
        yield from self.wait(lambda: d.go.isEnabled(), 'the wrong code to fail')
        self.out['wrong_code'] = d.message.text()
        self.grab(d, 'wrong_code')
        d.code.setText(RUN['code'])
        d.go.click()
        yield from self.wait(lambda: 'Allow' in d.message.text(), 'the Kobo to be asked')
        self.grab(d, 'allow')
        # The other side allows it, the window closes, and the books go out.
        box = yield from self.message('summary')
        self.out['sessions'] = len(nd.store.list())
        box.accept()
        yield
        first = nd.store.list()[0]

        # Again, only the book that could be sent: it asks, as it is waiting already.
        db = gui.current_db.new_api
        gui.library_view.select_rows([i for i in db.all_book_ids() if 'a story' in db.field_for('title', i)])
        yield
        del shown[:]
        self.later(nd.qaction.trigger)
        box = yield from self.message('again')
        box.bb.button(QDialogButtonBox.StandardButton.Yes).click()
        yield from self.wait(lambda: any(m.startswith('Sent') for m in shown), 'the second send')

        nd.fill_menu()
        self.out['menu'] = [a.text() for a in nd.menu.actions()]

        # The Sent window, and taking something back.
        self.later(nd.show_sent)
        w = yield from self.window('SentDialog')
        yield from self.wait(lambda: w.table.rowCount() == 3, 'the list of what was sent')
        self.grab(w, 'sent')
        self.out['sent_window'] = [[w.table.item(r, n).text() for n in range(4)] for r in range(3)] + [w.message.text()]
        w.table.selectRow(0)
        w.remove.click()
        yield from self.wait(lambda: w.table.rowCount() == 2, 'the list without it')

        # A second Kobo, in the menu and not as the default.
        self.later(nd.connect_kobo)
        d = yield from self.window('ConnectDialog')
        d.own.setChecked(True)
        d.relay.setText(RUN['relay'])
        d.code.setText(RUN['code2'])
        d.go.click()
        yield from self.wait(lambda: len(nd.store.list()) == 2, 'the second Kobo')
        yield from self.wait(lambda: any(m.startswith('Connected') for m in shown), 'the window to close')
        nd.fill_menu()
        self.out['menu_two'] = [a.text() for a in nd.menu.actions()]
        yield from self.wait(lambda: w.which.count() == 2, 'it to be in the Sent window')
        del shown[:]
        self.out['device_menu_first'] = [a.text() for a in device_menu()][:3]
        self.out['device_menu_enabled'] = [a.isEnabled() for a in device_menu()][:2]
        menu = gui.iactions['Send To Device'].qaction.menu()
        menu.popup(gui.mapToGlobal(gui.rect().center()))
        yield
        self.grab(menu, 'device_menu')
        menu.hide()
        gui.create_device_menu()  # as calibre does when email accounts change
        self.need(gui.iactions['Send To Device'].qaction.menu() is not menu, 'the same menu')
        self.out['device_menu_rebuilt'] = ours()
        gui.set_device_menu_items_state(False)
        self.out['device_menu_later'] = [len(device_menu()) - plain_count, [a.isEnabled() for a in device_menu()][:2]]
        next(a for a in device_menu() if '(2)' in a.text()).trigger()
        yield from self.wait(lambda: any(m.startswith('Sent') for m in shown), 'sending to the second')

        # Cancelling during a slow upload. The Sent window must see it, and then not.
        request, uploading, go_on = nd.web.request, threading.Event(), threading.Event()

        def slow(method, url, *a, **k):
            if method == 'PUT':
                uploading.set()
                go_on.wait(20)
            return request(method, url, *a, **k)
        nd.web.request = slow
        try:
            nd.send(first, db, [find_book(db, i) for i in gui.library_view.get_selected_ids()], again=True)
            yield from self.wait(uploading.is_set, 'the upload')
            w.person_refresh()
            yield from self.wait(lambda: any(w.table.item(r, 3).text() == 'Uploading' for r in range(w.table.rowCount())), 'Uploading in the list')
            self.out['uploading_removable'] = w.remove.isEnabled()
            job = nd.jobs[-1][1]
            job.kill()  # what the Jobs window's button does
            yield
        finally:
            go_on.set()
            nd.web.request = request
        yield from self.wait(lambda: job.is_finished and not nd.is_sending(first), 'the job to end')
        for _ in range(10):
            yield
        w.person_refresh()
        yield from self.wait(lambda: w.turn is None, 'the list')
        self.out['after_cancel'] = [w.table.item(r, 3).text() for r in range(w.table.rowCount())]
        self.out['after_cancel_bar'] = shown[-1]

        # The relay can't be reached: trying again works once it can.
        def broken(method, url, *a, **k):
            from calibre_plugins.nickeldrop.client import Unreachable
            raise Unreachable('No network <here>.')
        nd.web.request = broken
        del shown[:]
        self.later(nd.qaction.trigger)
        box = yield from self.message('unreachable')
        nd.web.request = request
        box.bb.button(QDialogButtonBox.StandardButton.Yes).click()
        box = yield from self.message('again_after_retry')
        box.bb.button(QDialogButtonBox.StandardButton.No).click()
        yield

        # Settings: formats, KEPUB, the default Kobo; disconnecting from there.
        self.later(nd.show_settings)
        cw = yield from self.window_with('ConfigWidget')
        self.grab(cw.window(), 'settings')
        self.out['settings_kobos'] = [cw.kobos.item(n).text() for n in range(cw.kobos.count())]
        for n in range(cw.formats.count()):
            cw.formats.item(n).setCheckState(Qt.CheckState.Unchecked)
        self.later(lambda: self.out.update(none_ticked=cw.validate()))
        box = yield from self.message('no_formats')
        box.accept()
        yield
        for n in range(cw.formats.count()):
            cw.formats.item(n).setCheckState(Qt.CheckState.Checked)
        cw.formats.setCurrentRow(2)
        cw.up.click()
        cw.kepub.setChecked(False)
        cw.kobos.setCurrentRow(1)
        cw.make_default.click()
        buttons = cw.window().findChild(QDialogButtonBox)
        buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        yield
        from calibre_plugins.nickeldrop import settings
        from calibre_plugins.nickeldrop.config import prefs
        self.out['saved'] = [list(settings.formats(prefs))[:3], settings.kepub(prefs),
                             nd.name_of(settings.default_kobo(prefs, nd.sessions()))]
        del shown[:]
        self.later(nd.qaction.trigger)  # to the second now, as EPUB
        yield from self.wait(lambda: any(m.startswith('Sent') for m in shown), 'sending as EPUB')
        self.out['as_epub'] = shown[-1]
        w.reject()

        for left in (1, 0):
            self.later(nd.show_settings)
            cw = yield from self.window_with('ConfigWidget')
            self.later(cw.disconnect_button.click)
            box = yield from self.message('disconnect')
            box.bb.button(QDialogButtonBox.StandardButton.Yes).click()
            yield from self.wait(lambda: cw.kobos.count() == left, 'disconnecting')
            cw.window().reject()
            yield

        # A session the Kobo no longer accepts.
        from calibre_plugins.nickeldrop.client import Session
        nd.store.save(Session(RUN['relay'], RUN['device'], 'f' * 32, 'calibre', bytes(32), created=1))
        self.later(nd.qaction.trigger)
        box = yield from self.message('removed')
        box.bb.button(QDialogButtonBox.StandardButton.Yes).click()
        yield from self.wait(lambda: not nd.store.list(), 'forgetting')

        # Cancelling the connect window.
        self.later(nd.connect_kobo)
        d = yield from self.window('ConnectDialog')
        d.reject()
        yield
        self.out['done'] = True
