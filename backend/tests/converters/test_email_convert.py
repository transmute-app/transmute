from email import policy
from email.parser import BytesParser, HeaderParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from lxml import html

from converters import EmailConverter, email_convert
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / 'assets' / 'samples'
needs_msg = pytest.mark.skipif(email_convert.extract_msg is None, reason='requires extract-msg')


def test_msg_is_the_only_eml_source(tmp_path, monkeypatch):
    targets = EmailConverter.get_formats_compatible_with('eml')
    assert 'eml' not in targets
    assert not EmailConverter('test.eml', str(tmp_path), 'eml', 'eml').can_convert()
    assert registry.get_converter_for_conversion('eml', 'msg') is None
    assert registry.get_converter_for_conversion('eml', 'pdf') is EmailConverter
    if email_convert.extract_msg is not None:
        assert registry.get_converter_for_conversion('msg', 'eml') is EmailConverter
        assert EmailConverter.get_formats_compatible_with('MSG') == targets | {'eml'}
        matrix = registry.get_format_compatibility_matrix()
        assert {fmt for fmt, outputs in matrix.items() if 'eml' in outputs} == {'msg'}

    monkeypatch.setattr(email_convert, 'extract_msg', None)
    assert not EmailConverter.get_formats_compatible_with('msg')
    assert not EmailConverter('test.msg', str(tmp_path), 'msg', 'eml').can_convert()
    assert EmailConverter.get_formats_compatible_with('eml') == targets


def export(source, tmp_path):
    converter = EmailConverter(str(source), str(tmp_path), 'msg', 'eml')
    [output] = converter.convert()
    assert Path(output) == tmp_path / source.with_suffix('.eml').name
    data = Path(output).read_bytes()
    assert b'\r\n\r\n' in data and b'\n' not in data.replace(b'\r\n', b'')
    message = BytesParser(policy=policy.default).parsebytes(data)
    assert all(not part.defects for part in message.walk())
    assert message['MIME-Version'] == '1.0'
    return message


@needs_msg
@pytest.mark.parametrize('filename', ['msg.msg', 'mail-inline.msg'])
def test_msg_headers_and_bodies(tmp_path, filename):
    path = SAMPLES / filename
    message = export(path, tmp_path)
    with email_convert.extract_msg.openMsg(str(path)) as source:
        headers = HeaderParser(policy=policy.default).parsestr(source.headerText)
        for key in ('Subject', 'From', 'To', 'Cc', 'Reply-To', 'Date', 'Message-ID', 'Received', 'X-Unsent'):
            assert message.get_all(key) == headers.get_all(key)
        assert message.get_body(('plain',)).get_content() == source.body
        body = html.fromstring(message.get_body(('html',)).get_content())
        assert body.text_content() == html.fromstring(source.htmlBody).text_content()
    assert 'Content-Transfer-Encoding' not in message
    assert message.get_boundary() != 'old-boundary'


@needs_msg
def test_msg_inline_image_and_attachment(tmp_path):
    path = SAMPLES / 'mail-inline.msg'
    message = export(path, tmp_path)
    [file] = message.iter_attachments()
    assert file.get_content_disposition() == 'attachment'
    [image] = message.get_body(('related',)).iter_attachments()
    assert image.get_content_disposition() == 'inline'
    body = html.fromstring(message.get_body(('html',)).get_content())
    with email_convert.extract_msg.openMsg(str(path)) as source:
        originals = {a.name: a for a in source.attachments}
        assert set(originals) == {image.get_filename(), file.get_filename()} == {'map.png', 'café.txt'}
        for part in (image, file):
            original = originals[part.get_filename()]
            assert part.get_content_type() == original.mimetype
            assert part.get_payload(decode=True) == original.data
        cid = originals['map.png'].contentId
        assert image['Content-ID'] == f'<{cid}>'
        assert body.xpath('//img/@src') == [f'cid:{cid}']


@needs_msg
def test_embedded_message_opens_as_a_named_email():
    with (
        email_convert.extract_msg.openMsg(str(SAMPLES / 'mail-inline.msg')) as outer,
        email_convert.extract_msg.openMsg(str(SAMPLES / 'msg.msg')) as original,
    ):
        outer.attachments.append(SimpleNamespace(
            type='msg', data=original, dataType=type(original), name='original.msg',
        ))
        message = outer.asEmailMessage()
        EmailConverter._prepare_mime(outer, message)
        reopened = BytesParser(policy=policy.default).parsebytes(message.as_bytes(policy=policy.SMTP))
        _, forwarded = reopened.iter_attachments()
        assert forwarded.get_content_type() == 'message/rfc822'
        assert forwarded.get_filename() == 'original.eml'
        assert forwarded.get_content()['Subject'] == original.subject
        assert forwarded.get_content().get_body(('plain',)).get_content() == original.body


@needs_msg
def test_msg_without_transport_headers(tmp_path):
    from extract_msg.ole_writer import OleWriter

    writer = OleWriter()
    with email_convert.extract_msg.openMsg(str(SAMPLES / 'mail-inline.msg')) as source:
        writer.fromMsg(source)
    writer.deleteEntry('__substg1.0_007D001F')  # PR_TRANSPORT_MESSAGE_HEADERS
    path = tmp_path / 'draft.msg'
    writer.write(str(path))
    message = export(path, tmp_path)
    assert message['Subject'] == 'Café route – 東京'
    assert message['From'] == 'Ava Martin <ava@example.org>'
    assert message['To'] == 'Robin Lee <robin@example.org>'
    assert message['Cc'] == 'Pat Lane <pat@example.org>'
    assert message['Message-ID'] == '<notes@example.org>'


@needs_msg
def test_corrupt_msg_does_not_replace_existing_eml(tmp_path):
    path = tmp_path / 'broken.msg'
    path.write_bytes(b'not an Outlook file')
    target = path.with_suffix('.eml')
    target.write_bytes(b'previous')
    converter = EmailConverter(str(path), str(tmp_path), 'msg', 'eml')
    assert converter.convert(overwrite=False) == [str(target)]
    with pytest.raises(RuntimeError, match='Outlook message'):
        converter.convert()
    assert target.read_bytes() == b'previous'
