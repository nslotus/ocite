"""Pull plain text out of an upload. Shared by the Telegram bot and the HTTP API."""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET


def extract(name: str, payload: bytes) -> str:
    lower = name.lower()
    if lower.endswith((".txt", ".md")):
        return payload.decode("utf-8", errors="replace")
    if lower.endswith(".docx"):
        return docx_text(payload)
    if lower.endswith(".pdf"):
        return pdf_text(payload)
    raise ValueError("Send a .txt, .md, .docx, or .pdf file.")


def docx_text(payload: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("The document could not be read.") from exc
    root = ET.fromstring(xml)
    texts = [node.text for node in root.iter() if node.tag.endswith("}t") and node.text]
    return "\n".join(texts)


def pdf_text(payload: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF needs pypdf on the server. Send .txt or .docx for now.") from exc
    try:
        reader = PdfReader(io.BytesIO(payload))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise ValueError("The PDF could not be read.") from exc
