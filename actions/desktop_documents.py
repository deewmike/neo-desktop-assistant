"""Small, dependency-free writer for plain paragraphs in a Word document."""
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED


def write_docx(stream, content):
    word = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    ET.register_namespace('w', word)
    document = ET.Element(f'{{{word}}}document')
    body = ET.SubElement(document, f'{{{word}}}body')
    for line in content.split('\n'):
        paragraph = ET.SubElement(body, f'{{{word}}}p')
        run = ET.SubElement(paragraph, f'{{{word}}}r')
        text = ET.SubElement(run, f'{{{word}}}t', {'{http://www.w3.org/XML/1998/namespace}space': 'preserve'})
        text.text = line
    with ZipFile(stream, 'w', compression=ZIP_DEFLATED) as package:
        package.writestr('[Content_Types].xml', '''
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>'''.strip())
        package.writestr('_rels/.rels', '''
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>'''.strip())
        package.writestr('word/document.xml', ET.tostring(document, encoding='utf-8', xml_declaration=True))
