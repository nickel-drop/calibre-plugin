"""
books.py with a real library, in calibre's own Python. Safe while calibre is open: set
CALIBRE_CONFIG_DIRECTORY to a new folder first, so it uses settings of its own.

    calibre-debug tests/books_check.py
"""
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

if not os.environ.get('CALIBRE_CONFIG_DIRECTORY'):
    sys.exit('Set CALIBRE_CONFIG_DIRECTORY first.')
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import load  # noqa: E402, F401
from calibre.ebooks.metadata.book.base import Metadata  # noqa: E402
from calibre.ebooks.metadata.meta import get_metadata  # noqa: E402
from calibre.library import db as open_library  # noqa: E402
from nickeldrop.books import find_book, prepare  # noqa: E402
from nickeldrop.send import file_name  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    failed += not ok
    print('PASS' if ok else 'FAIL', name, flush=True)


class Log(list):
    def __call__(self, *a):
        self.append(' '.join(map(str, a)))

    def exception(self, *a):
        import traceback
        self.append(' '.join(map(str, a)) + traceback.format_exc())


def image(colour):
    from qt.core import QBuffer, QColor, QImage, QIODevice
    i = QImage(300, 400, QImage.Format.Format_RGB32)
    i.fill(QColor(colour))
    b = QBuffer()
    b.open(QIODevice.OpenModeFlag.WriteOnly)
    i.save(b, 'JPEG')
    return bytes(b.data())


OPF = '''<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="i">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Old title</dc:title><dc:creator>Old author</dc:creator>
<dc:language>en</dc:language><dc:identifier id="i">x</dc:identifier></metadata>
<manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/><item id="n" href="t.ncx" media-type="application/x-dtbncx+xml"/></manifest>
<spine toc="n"><itemref idref="a"/></spine></package>'''
NCX = '''<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head/><docTitle><text>t</text></docTitle>
<navMap><navPoint id="p" playOrder="1"><navLabel><text>One</text></navLabel><content src="a.xhtml"/></navPoint></navMap></ncx>'''
PAGE = '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body><p>Once upon a time. The end.</p></body></html>'
CONTAINER = '''<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
<rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'''
ENCRYPTED = '''<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#">
<EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/><CipherData><CipherReference URI="a.xhtml"/></CipherData></EncryptedData></encryption>'''


def epub(**more):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        files = {'META-INF/container.xml': CONTAINER, 'c.opf': OPF, 't.ncx': NCX, 'a.xhtml': PAGE, **more.get('files', {})}
        for name, data in files.items():
            z.writestr(name, data, zipfile.ZIP_DEFLATED)
    return b.getvalue()


def text_of(path):
    with zipfile.ZipFile(path) as z:
        return ''.join(z.read(n).decode('utf-8', 'replace') for n in z.namelist() if n.endswith(('.xhtml', '.html', '.opf')))


def pdf():
    from qt.core import QPdfWriter, QPainter
    path = os.path.join(tempfile.gettempdir(), f'nd{os.getpid()}.pdf')
    w = QPdfWriter(path)
    p = QPainter(w)
    p.drawText(100, 100, 'Hello')
    p.end()
    data = Path(path).read_bytes()
    os.remove(path)
    return data


def main():
    from calibre.gui2 import must_use_qt
    must_use_qt()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        lib = os.path.join(t, 'library')
        os.mkdir(lib)
        legacy = open_library(lib)
        legacy.create_custom_column('secret', 'Secret', 'text', False)
        legacy.close()
        legacy = open_library(lib)
        db = legacy.new_api

        def add(title, author, **formats):
            mi = Metadata(title, [author])
            book_id = db.create_book_entry(mi)
            for fmt, data in formats.items():
                db.add_format(book_id, fmt, io.BytesIO(data), run_hooks=False)
            return book_id

        def made(book_id, **kw):
            made.n += 1
            folder = os.path.join(t, f'out{made.n}')
            os.mkdir(folder)
            made.log = Log()
            book = find_book(db, book_id)
            before = db.format(book_id, book.fmt)
            p = prepare(db, book, folder, made.log, **kw)
            check('  the library file is unchanged', db.format(book_id, book.fmt) == before)
            return p, file_name(book, p.ext)
        made.n = 0

        def meta(path, fmt):
            with open(path, 'rb') as f:
                return get_metadata(f, fmt)

        print('EPUB')
        a = add('Nowy tytuł', '村上', epub=epub(), mobi=b'x', pdf=b'x')
        db.set_cover({a: image('red')})
        db.set_field('#secret', {a: 'my private note'})
        p, name = made(a)
        check('is made a KEPUB', name == 'Nowy tytuł - 村上.kepub.epub' and 'koboSpan' in text_of(p.path) and not made.log)
        mi = meta(p.path, 'epub')
        check('has calibre’s title and author', (mi.title, mi.authors) == ('Nowy tytuł', ['村上']))
        check('has calibre’s cover', bool(mi.cover_data and mi.cover_data[1]) and len(mi.cover_data[1]) > 100)
        check('leaves out custom columns', 'private note' not in text_of(p.path))
        size = os.path.getsize(p.path)
        p, _ = made(a)
        check('comes out the same size again', os.path.getsize(p.path) == size)
        p, name = made(a, kepub=False)
        check('stays EPUB when asked', name.endswith('村上.epub') and 'koboSpan' not in text_of(p.path) and meta(p.path, 'epub').title == 'Nowy tytuł')

        print('KEPUB in the library')
        a = add('Ready', 'A', kepub=Path(made(add('x', 'y', epub=epub()))[0].path).read_bytes(), epub=epub())
        p, name = made(a)
        check('is preferred, with calibre’s title', name == 'Ready - A.kepub.epub' and meta(p.path, 'epub').title == 'Ready' and 'koboSpan' in text_of(p.path))

        print('PDF')
        p, name = made(add('A PDF', 'B', pdf=pdf()))
        check('keeps its type, with calibre’s title', name == 'A PDF - B.pdf' and meta(p.path, 'pdf').title == 'A PDF')

        print('CBZ, TXT')
        cbz = io.BytesIO()
        with zipfile.ZipFile(cbz, 'w') as z:
            z.writestr('1.jpg', image('blue'))
        p, name = made(add('Comic', 'C', cbz=cbz.getvalue()))
        check('a comic is sent, and opens', name == 'Comic - C.cbz' and '1.jpg' in zipfile.ZipFile(p.path).namelist())
        p, name = made(add('Text', 'T', txt=b'plain words'))
        check('a text is sent as it is', name == 'Text - T.txt' and Path(p.path).read_bytes() == b'plain words')

        print('Copy-protected EPUB')
        p, name = made(add('Locked', 'L', epub=epub(files={'META-INF/encryption.xml': ENCRYPTED})))
        check('goes as EPUB, and says why', name == 'Locked - L.epub' and 'DRM' in p.note)

        print('Broken EPUB')
        p, name = made(add('Broken', 'B', epub=b'not a zip'))
        check('goes as it is, and says so', name == 'Broken - B.epub' and "couldn't" in p.note and Path(p.path).read_bytes() == b'not a zip')
        check('the log has the reason', any('Broken' in line for line in made.log))

        print('Others')
        _, name = made(add('x' * 300, 'y' * 100, epub=epub()))
        check('a long name keeps .kepub.epub', len(name) == 120 and name.endswith('x.kepub.epub'))
        check('AZW3 only: nothing to send', find_book(db, add('Z', 'Z', azw3=b'x')).fmt == '')
        check('no files: nothing to send', find_book(db, add('Z', 'Z')).fmt == '')
        b = find_book(db, add('S', 'S', epub=epub()))
        check('the size is known', b.size == len(epub()))
        gone = find_book(db, add('G', 'G', epub=epub()))
        db.remove_formats({gone.id: ['EPUB']})
        try:
            prepare(db, gone, t, Log())
            check('a file that is gone is an error', False)
        except Exception:
            check('a file that is gone is an error', True)
        legacy.close()
    print('All passed' if not failed else f'{failed} failed')
    sys.stdout.flush()
    sys.exit(bool(failed))


main()
