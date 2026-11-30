"""From a book in the library to the file that's sent: a copy with calibre's metadata, EPUB as KEPUB.
The library's own files are never changed."""
import os
import shutil

from calibre.ebooks import DRMError
from calibre.ebooks.metadata.meta import set_metadata

from .send import Book, Prepared
from .settings import FORMATS


def find_book(db, book_id, order=FORMATS):
    formats = {f.upper() for f in db.formats(book_id)}
    fmt = next((f for f in order if f in formats), '')
    size = (db.format_metadata(book_id, fmt) or {}).get('size') or 0 if fmt else 0
    return Book(book_id, db.field_for('title', book_id) or 'Unknown',
                ' & '.join(db.field_for('authors', book_id) or ()), fmt, size)


def prepare(db, book, folder, log, kepub=True):
    """Makes the file in `folder`, which only holds this book."""
    ext = book.fmt.lower()
    path = os.path.join(folder, 'book.' + ext)
    db.copy_format_to(book.id, book.fmt, path)
    path = with_metadata(db, book, path, ext, log)
    if ext == 'kepub':
        return Prepared(path, 'kepub.epub')
    if ext != 'epub' or not kepub:
        return Prepared(path, ext)
    out = os.path.join(folder, 'converted.kepub')
    try:
        from calibre.ebooks.oeb.polish.kepubify import kepubify_path
        kepubify_path(path, outpath=out)
        return Prepared(out, 'kepub.epub')
    except DRMError:
        return Prepared(path, ext, 'It is copy-protected (DRM), so it went as EPUB.')
    except Exception:
        log.exception(f'No KEPUB: {book.title}')
        return Prepared(path, ext, "It couldn't be made into a KEPUB, so it went as EPUB.")


def with_metadata(db, book, path, ext, log):
    """The path of a copy with calibre's metadata and cover, or of the file as it was if that fails."""
    changed = os.path.join(os.path.dirname(path), 'changed.' + ext)
    problems = []
    try:
        mi = db.get_metadata(book.id, get_cover=True, cover_as_data=True)
        mi.set_all_user_metadata({})  # custom columns are the person's own notes; the Kobo has no use for them
        shutil.copyfile(path, changed)
        with open(changed, 'r+b') as f:
            set_metadata(f, mi, stream_type=ext, report_error=lambda mi, fmt, why: problems.append(why))
    except Exception:
        log.exception(f'Metadata not updated: {book.title}')
        return path
    if problems:
        log(f'Metadata not updated: {book.title}\n{problems[0]}')
        return path
    return changed
