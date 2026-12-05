"""Extract page text for FAQ drafts without opening PDF actions or attachments."""

import logging
from io import BytesIO

from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError, PyPdfError

MAX_PDF_BYTES = 1024 * 1024
MAX_PDF_PAGES = 20
MAX_PDF_TEXT_CHARS = 30_000
MAX_DECODED_STREAM_BYTES = 2 * 1024 * 1024

# Parser diagnostics can include fragments of the input.
pdf_logger = logging.getLogger("pypdf")
pdf_logger.addHandler(logging.NullHandler())
pdf_logger.propagate = False


class PdfImportError(ValueError):
    """A safe, actionable message for an invalid upload."""


def extract_pdf_pages(data: bytes) -> dict[int, str]:
    """Return nonempty page text keyed by the original one-based page number."""
    if len(data) > MAX_PDF_BYTES:
        raise PdfImportError("The PDF is larger than 1 MiB. Upload a smaller PDF.")
    if not data:
        raise PdfImportError("The file is empty. Upload a PDF with selectable text.")
    if not data.startswith(b"%PDF-"):
        raise PdfImportError("This is not a PDF. Export the document as a PDF with selectable text.")

    try:
        with apply_configuration(
            page_tree_maximum_entries=MAX_PDF_PAGES * 4,
            maximum_declared_stream_length=MAX_DECODED_STREAM_BYTES,
            array_based_stream_maximum_output_length=MAX_DECODED_STREAM_BYTES,
            zlib_maximum_output_length=MAX_DECODED_STREAM_BYTES,
            lzw_maximum_output_length=MAX_DECODED_STREAM_BYTES,
            run_length_maximum_output_length=MAX_DECODED_STREAM_BYTES,
            brotli_maximum_output_length=MAX_DECODED_STREAM_BYTES,
            stream_decoding_work_maximum_length=MAX_DECODED_STREAM_BYTES * 4,
            xform_maximum_invocations_per_extraction=100,
            jbig2dec_binary=None,
        ):
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise PdfImportError("This PDF is encrypted. Upload an unlocked copy.")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise PdfImportError(f"The PDF has more than {MAX_PDF_PAGES} pages. Split it and try again.")

            pages: dict[int, str] = {}
            total_chars = 0
            for number, page in enumerate(reader.pages, start=1):
                page_text = page.extract_text().strip()
                total_chars += len(page_text)
                if total_chars > MAX_PDF_TEXT_CHARS:
                    raise PdfImportError("The PDF has too much text. Upload a shorter section.")
                if page_text:
                    pages[number] = page_text
            if pages:
                return pages
            if any(page.images.keys() for page in reader.pages):
                raise PdfImportError("This PDF appears to be scanned. Upload a copy with selectable text.")
    except PdfImportError:
        raise
    except LimitReachedError:
        raise PdfImportError("The PDF is too complex to process. Upload a smaller, simpler export.") from None
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        raise PdfImportError("This PDF could not be read. Re-export the document and try again.") from None
    raise PdfImportError("The PDF has no selectable text. Upload a PDF that contains document text.")
