"""Sends a list of books, one after the other. No Qt and no calibre in here."""
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field

from .client import Cancelled, NickelDropError, NotConnected, RelayError, Unreachable, WrongClock

NAME_MAX = 120  # the Kobo cuts names over 150 characters, and then .kepub.epub loses its .kepub


@dataclass
class Book:
    id: int
    title: str
    author: str
    fmt: str = ''   # the format to send; '' if there's none that can be sent
    size: int = 0   # of the file in the library


@dataclass
class Prepared:
    path: str
    ext: str        # 'epub', 'kepub.epub', ...
    note: str = ''  # something the person should know


@dataclass
class Result:
    sent: list = field(default_factory=list)      # titles
    failed: list = field(default_factory=list)    # (title, why)
    notes: list = field(default_factory=list)     # (title, note), of books that were sent
    already: list = field(default_factory=list)   # Books that are waiting for the Kobo already
    cancelled: bool = False
    retry: list = field(default_factory=list)     # Books worth another try as they are (the network, the clock)
    disconnected: bool = False                    # the Kobo no longer accepts calibre


def file_name(book, ext):
    """'Title - Author.kepub.epub'"""
    stem = ' - '.join(x for x in (book.title.strip(), book.author.strip()) if x)
    stem = re.sub(r'[\x00-\x1f\x7f\\/:*?"<>|]', '_', stem)[:NAME_MAX - len(ext) - 1].strip(' .')
    return f'{stem or "Book"}.{ext}'


def megabytes(n):
    if n < 104858:
        return f'{max(1, round(n / 1024))} KB'
    return f'{n / 1048576:.0f} MB' if n >= 10485760 else f'{n / 1048576:.1f} MB'


class Room:
    """
    What the relay still takes, as far as this sender knows: it can't see what others sent, so the
    relay may refuse more than this does.
    """

    def __init__(self, limits, sent):
        self.waiting = [i for i in sent if i.get('state') in ('waiting', 'uploading')]
        self.max_file, self.max_total, self.max_items = (
            v if isinstance(v, (int, float)) and v > 0 else float('inf')
            for v in (limits.get('max_file'), limits.get('max_total'), limits.get('max_items')))
        self.items = len(self.waiting)
        self.total = sum(i['size'] for i in self.waiting if isinstance(i.get('size'), (int, float)))

    def check_file(self, size):
        if size > self.max_file:
            raise NickelDropError(f'It is too big for the relay: {megabytes(size)}, and the limit is {megabytes(self.max_file)}.')

    def check(self, size):
        self.check_file(size)
        if self.items >= self.max_items:
            raise NickelDropError(f'{self.items} things are waiting for the Kobo already, and the relay keeps no more. '
                                  'Send it once the Kobo has collected some.')
        if self.total + size > self.max_total:
            raise NickelDropError(f'There is no room: the relay keeps {megabytes(self.max_total)} for the Kobo, and '
                                  f'{megabytes(self.total)} is waiting already. Send it once the Kobo has collected some.')

    def add(self, size):
        self.items += 1
        self.total += size

    def has(self, name, size):
        return any(i.get('name') == name and i.get('size') == size and i.get('state') == 'waiting' for i in self.waiting)


def send_books(client, books, prepare, again=False, *, abort, notifications, log):
    """
    prepare(book, folder, log) makes the file to send: a Prepared. abort, notifications and log are a
    calibre ThreadedJob's. `again`: send books that are waiting already too.
    Never raises: after the person kills the job, calibre can't take an exception from it.
    """
    result = Result()

    def failed(n, e):
        """Notes the failure; true if the next book would fail the same way."""
        result.failed.append((books[n].title, str(e)))
        log(f'Not sent: {books[n].title}: {e}')
        result.disconnected = isinstance(e, NotConnected)
        if isinstance(e, (Unreachable, WrongClock)):
            result.retry = books[n:]
        stop = isinstance(e, (NotConnected, WrongClock, Unreachable)) or (
            isinstance(e, RelayError) and e.status in (404, 409, 429))
        if stop:
            result.failed += [(b.title, 'Not tried, after the problem above.') for b in books[n + 1:]]
        return stop

    if abort.is_set():
        result.cancelled = True
        return result
    try:
        client.status()  # the Kobo's name, if it changed
        room = Room(client.limits(), client.sent())
    except NickelDropError as e:
        if not failed(0, e):
            result.failed += [(b.title, 'Not tried, after the problem above.') for b in books[1:]]
        return result

    # mkdtemp: the folder is this user's own.
    with tempfile.TemporaryDirectory(prefix='nickeldrop-', ignore_cleanup_errors=True) as top:
        for n, book in enumerate(books):
            if abort.is_set():
                result.cancelled = True
                break

            def progress(done, size, n=n, book=book):
                notifications.put(((n + done / max(size, 1)) / len(books), f'Sending {book.title}'))

            folder = os.path.join(top, str(n))
            try:
                if not book.fmt:
                    raise NickelDropError('It has no file the Kobo can read.')
                room.check(book.size)  # before the work of preparing it
                notifications.put((n / len(books), f'Preparing {book.title}'))
                os.mkdir(folder)
                made = prepare(book, folder, log)
                size, name = os.path.getsize(made.path), file_name(book, made.ext)
                if not again and room.has(name, size):
                    result.already.append(book)
                    log(f'Waiting already: {book.title}')
                    continue
                room.check(size)
                client.send_file(made.path, name, progress, abort.is_set)
                room.add(size)
                result.sent.append(book.title)
                if made.note:
                    result.notes.append((book.title, made.note))
                log(f'Sent: {book.title}. {made.note}')
            except Cancelled:
                result.cancelled = True
                break
            except NickelDropError as e:
                if failed(n, e):
                    break
            except Exception as e:
                result.failed.append((book.title, f"The book's file can't be read ({e})"))
                log.exception(f'Not sent: {book.title}')
            finally:
                shutil.rmtree(folder, ignore_errors=True)
    return result


def summary(result, kobo):
    """One line for the status bar."""
    n = len(result.sent)
    if not n:
        if result.cancelled:
            return 'Cancelled: nothing was sent'
        return 'Nothing new was sent' if result.already and not result.failed else 'Nothing was sent'
    what = f'“{result.sent[0]}”' if n == 1 else f'{n} books'
    line = f'Sent {what} to {kobo}. It collects {"it" if n == 1 else "them"} when its Wi-Fi is on.'
    if len(result.notes) == 1:
        line += f' {result.notes[0][1]}' if n == 1 else f' “{result.notes[0][0]}”: {result.notes[0][1]}'
    elif result.notes:
        line += f' {len(result.notes)} went as EPUB, not KEPUB (the job has the details).'
    return line + (' The rest was cancelled.' if result.cancelled else '')
