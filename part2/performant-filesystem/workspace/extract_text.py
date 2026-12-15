import resource
import subprocess
import sys
from io import TextIOWrapper
from tempfile import TemporaryFile


# shortcut: 2 MiB of extracted text per file, split larger documents across index rows if needed.
MAX_TEXT_BYTES = 2 * 1024 * 1024


def text_segments(document_format, filename):
    if document_format == "text":
        with open(filename, encoding="utf-8-sig") as source:
            yield from iter(lambda: source.read(64 * 1024), "")
    elif document_format == "pdf":
        from pypdf import PdfReader

        for page in PdfReader(filename).pages:
            yield page.extract_text() + "\n"
    elif document_format == "docx":
        from docx import Document

        yield from word_segments(Document(filename))
    elif document_format == "doc":
        with TemporaryFile() as output:
            options = {"stdout": output, "stderr": subprocess.DEVNULL, "check": True, "timeout": 8}
            try:
                subprocess.run(["antiword", "-m", "UTF-8.txt", filename], **options)
            except (FileNotFoundError, subprocess.SubprocessError):
                # Catdoc passes non-OLE inputs through as text.
                with open(filename, "rb") as source:
                    if source.read(8) != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                        raise
                output.seek(0)
                output.truncate()
                subprocess.run(["catdoc", "-d", "utf-8", filename], **options)
            output.seek(0)
            with TextIOWrapper(output, encoding="utf-8") as text:
                yield from iter(lambda: text.read(64 * 1024), "")
    else:
        raise ValueError("Unsupported document format")


def word_segments(container):
    from docx.text.paragraph import Paragraph

    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            yield block.text + "\n"
        else:
            for row in block.rows:
                for cell in row.cells:
                    yield from word_segments(cell)


def main():
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2, 384 * 1024**2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_TEXT_BYTES, MAX_TEXT_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    total = 0
    for segment in text_segments(*sys.argv[1:]):
        text = segment.replace("\x00", " ").encode("utf-8")
        total += len(text)
        if total > MAX_TEXT_BYTES:
            raise ValueError("Extracted content is too large")
        sys.stdout.buffer.write(text)


if __name__ == "__main__":
    main()
