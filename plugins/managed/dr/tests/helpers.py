from pathlib import Path
from zipfile import ZipFile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(path: Path, paragraphs=(), tables=(), insertions=(), track_changes=True, comments=0, application="Microsoft Office Word"):
    body = []
    for text in paragraphs:
        body.append(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")
    for table in tables:
        rows = []
        for row in table:
            cells = ""
            for cell in row:
                text = cell["text"] if isinstance(cell, dict) else cell
                span = f'<w:tcPr><w:gridSpan w:val="{cell["gridSpan"]}"/></w:tcPr>' if isinstance(cell, dict) and cell.get("gridSpan") else ""
                cells += f"<w:tc>{span}<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
            rows.append(f"<w:tr>{cells}</w:tr>")
        body.append(f"<w:tbl>{''.join(rows)}</w:tbl>")
    for text in insertions:
        body.append(f"<w:p><w:ins w:id=\"1\" w:author=\"dr\" w:date=\"2026-01-01T00:00:00Z\"><w:r><w:t>{text}</w:t></w:r></w:ins></w:p>")
    document = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{"".join(body)}</w:body></w:document>'
    settings = f'<?xml version="1.0" encoding="UTF-8"?><w:settings xmlns:w="{W}">{"<w:trackRevisions/>" if track_changes else ""}</w:settings>'
    app = f'<?xml version="1.0" encoding="UTF-8"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>{application}</Application></Properties>'
    comments_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:comments xmlns:w="{W}">' + "".join(f'<w:comment w:id="{index}" w:author="reviewer"><w:p><w:r><w:t>note</w:t></w:r></w:p></w:comment>' for index in range(comments)) + "</w:comments>"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/settings.xml", settings)
        archive.writestr("docProps/app.xml", app)
        if comments:
            archive.writestr("word/comments.xml", comments_xml)
    return path
