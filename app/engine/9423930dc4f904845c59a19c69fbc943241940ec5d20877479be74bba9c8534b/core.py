"""Browser-local HWP/HWPX reader and BIFF8 writer for CPython/Pyodide."""

import io
import json
import re
import unicodedata
import zipfile
import zlib
import xml.etree.ElementTree as ET
from copy import deepcopy
from datetime import datetime

import olefile
import xlrd
import xlwt
from xlutils.filter import XLRDReader, process

from activity_parser import calc_duration, normalize_text, to_hhmm, to_yyyymmdd, extract_mentor_name
from xls_styles import TemplateWriter, copy_row_height, copy_template_cell

TARGET = '봉사자 실적 정보 양식'
CONTRACT_VERSION = 1
MAX_BODY = 32 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_XML_DEPTH = 128
MAX_XML_NODES = 200000
MAX_FILE_READ = 64 * 1024 * 1024
MAX_HWP_HEADER = 4096
MAX_HWP_RECORDS = 200000
MAX_PREVIEW_ROWS = 200
DATE = re.compile(r'[0-9]{4}[ \t]*[.\-/년][ \t]*[0-9]{1,2}[ \t]*[.\-/월][ \t]*[0-9]{1,2}(?![0-9])[ \t]*(?:\.+|일)?[ \t]*(?:\([월화수목금토일]\))?')
# Keep malformed numeric tokens as candidates, rather than truncating or losing them.
CANDIDATE = re.compile(r'^(?:활동일자\s*[:：]?\s*)?[\[【(\s]*(?P<date>[0-9]{4,}[ \t]*[.\-/년][ \t]*[0-9]+[ \t]*[.\-/월][ \t]*[0-9]+[ \t]*(?:\.+|일)?[ \t]*(?:\([월화수목금토일]\))?)')
TIMES = re.compile(r'^(?:활동시간\s*[:：]?\s*)?[\[【(]?\s*([0-9]{1,2}\s*(?::|시)\s*[0-9]{2}(?![0-9:])\s*분?)\s*[~-]\s*([0-9]{1,2}\s*(?::|시)\s*[0-9]{2}(?![0-9:])\s*분?)')


class ProofError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class RangeFile(io.RawIOBase):
    def __init__(self, size, callback):
        self.size, self.callback, self.position = size, callback, 0
        self.bytes_read = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        position = offset + (self.position if whence == 1 else self.size if whence == 2 else 0)
        if position < 0 or whence not in (0, 1, 2):
            raise ProofError('FILE_READ_FAILED')
        self.position = position
        return position

    def read(self, length=-1):
        count = min(self.size - self.position, self.size if length < 0 else length)
        if count <= 0:
            return b''
        # Bound metadata reads too, before the JS bridge allocates its buffer.
        if count > MAX_FILE_READ - self.bytes_read:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        self.bytes_read += count
        result = self.callback(self.position, count)
        data = bytes(result.to_py() if hasattr(result, 'to_py') else result)
        if len(data) != count:
            raise ProofError('FILE_READ_FAILED')
        self.position += count
        return data


def limited_inflate(data):
    for mode in (-15, 15):
        decoder = zlib.decompressobj(mode)
        try:
            output = decoder.decompress(data, MAX_BODY + 1)
        except zlib.error:
            continue
        if len(output) > MAX_BODY or decoder.unconsumed_tail:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        if not decoder.eof:
            raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
        return output
    raise ProofError('HWP_STRUCTURE_UNSUPPORTED')


def decode_hwp_paragraph(data):
    if len(data) % 2:
        raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
    pieces, offset, start = [], 0, 0
    # HWP 5.0 table 6: inline/extended controls occupy eight WCHARs,
    # including their payload and repeated closing code, not one character.
    try:
        while offset < len(data):
            code = data[offset] | data[offset + 1] << 8
            if code >= 32:
                offset += 2
                continue
            if start < offset:
                pieces.append(data[start:offset].decode('utf-16le'))
            width = 16 if 1 <= code <= 23 and code not in (10, 13) else 2
            if offset + width > len(data):
                raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
            if width == 16 and data[offset + 14:offset + 16] != data[offset:offset + 2]:
                raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
            replacement = {9: '\t', 10: '\n', 13: '\n', 24: '-', 30: ' ', 31: ' '}.get(code)
            if replacement:
                pieces.append(replacement)
            offset += width
            start = offset
        if start < len(data):
            pieces.append(data[start:].decode('utf-16le'))
    except UnicodeError as exc:
        raise ProofError('HWP_STRUCTURE_UNSUPPORTED') from exc
    return ''.join(pieces)


def read_hwp(stream):
    try:
        return read_hwp_body(stream)
    except (OSError, ValueError, IndexError) as exc:
        raise ProofError('HWP_STRUCTURE_UNSUPPORTED') from exc


def read_hwp_body(stream):
    with olefile.OleFileIO(stream) as document:
        # olefile materializes the entire stream in openstream(), not read().
        header_size = document.get_size('FileHeader')
        if header_size > MAX_HWP_HEADER:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        with document.openstream('FileHeader') as source:
            header = source.read(MAX_HWP_HEADER + 1)
        if len(header) != header_size:
            raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
        if not header.startswith(b'HWP Document File') or len(header) < 40:
            raise ProofError('FILE_SIGNATURE_MISMATCH')
        flags = int.from_bytes(header[36:40], 'little')
        if flags & 6:
            raise ProofError('HWP_PROTECTED')
        entries = document.listdir()
        if len(entries) > MAX_ENTRIES:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        sections = [p for p in entries if len(p) == 2 and p[0] == 'BodyText' and re.fullmatch(r'Section\d+', p[1])]
        if not sections:
            raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
        pieces, total, records = [], 0, 0
        for section in sorted(sections, key=lambda p: int(p[1][7:])):
            section_size = document.get_size(section)
            if section_size > MAX_BODY:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
            with document.openstream(section) as content:
                data = content.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
            if len(data) != section_size:
                raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
            data = limited_inflate(data) if flags & 1 else data
            total += len(data)
            if total > MAX_BODY:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
            offset = 0
            while offset < len(data):
                records += 1
                if records > MAX_HWP_RECORDS:
                    raise ProofError('DOCUMENT_RESOURCE_LIMIT')
                if offset + 4 > len(data):
                    raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
                record = int.from_bytes(data[offset:offset + 4], 'little')
                offset += 4
                size = record >> 20
                if size == 4095:
                    if offset + 4 > len(data):
                        raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
                    size = int.from_bytes(data[offset:offset + 4], 'little')
                    offset += 4
                if offset + size > len(data):
                    raise ProofError('HWP_STRUCTURE_UNSUPPORTED')
                if record & 1023 == 67:
                    text = decode_hwp_paragraph(data[offset:offset + size])
                    if text.strip():
                        pieces.append(text)
                offset += size
        return '\n'.join(pieces), total


class DocumentTreeBuilder(ET.TreeBuilder):
    def __init__(self, nodes_seen=0):
        super().__init__()
        self.depth = 0
        self.nodes = nodes_seen

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > MAX_XML_DEPTH or self.nodes > MAX_XML_NODES:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        return super().start(tag, attrs)

    def end(self, tag):
        result = super().end(tag)
        self.depth -= 1
        return result

    def doctype(self, *_):
        raise ProofError('HWPX_INVALID_ARCHIVE')


def read_hwpx(stream):
    try:
        return read_hwpx_body(stream)
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError, RuntimeError, zlib.error) as exc:
        raise ProofError('HWPX_INVALID_ARCHIVE') from exc


def read_hwpx_body(stream):

    def tag(element):
        return element.tag.rsplit('}', 1)[-1]

    def paragraph_text(node):
        parts = [node.text] if tag(node) == 't' and node.text else []
        for child in node:
            kind = tag(child)
            if kind == 'p':
                continue
            if kind in ('lineBreak', 'br'):
                parts.append('\n')
            elif kind == 'tab':
                parts.append(' ')
            else:
                parts.append(paragraph_text(child))
            if tag(node) == 't' and child.tail:
                parts.append(child.tail)
        return ''.join(parts)

    with zipfile.ZipFile(stream) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ProofError('DOCUMENT_RESOURCE_LIMIT')
        sections = []
        for info in infos:
            if info.filename.startswith('/') or '..' in info.filename.replace('\\', '/').split('/'):
                raise ProofError('HWPX_INVALID_ARCHIVE')
            match = re.fullmatch(r'Contents/section(\d+)\.xml', info.filename)
            if match:
                sections.append((int(match[1]), info))
        if not sections or len({n for n, _ in sections}) != len(sections):
            raise ProofError('HWPX_INVALID_ARCHIVE')
        pieces, total, xml_nodes = [], 0, 0
        for _, info in sorted(sections, key=lambda pair: pair[0]):
            if info.file_size > MAX_BODY:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
            with archive.open(info) as source:
                data = source.read(MAX_BODY - total + 1)
            total += len(data)
            if total > MAX_BODY:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
            builder = DocumentTreeBuilder(xml_nodes)
            root = ET.fromstring(data, parser=ET.XMLParser(target=builder))
            xml_nodes = builder.nodes
            for node in root.iter():
                if tag(node) == 'p':
                    value = paragraph_text(node).strip()
                    if value:
                        pieces.append(value)
        return '\n'.join(pieces), total


def issue(code, row_id=None):
    return {'code': code, 'rowIds': [row_id] if row_id else [],
            'severity': 'warning' if code.endswith('_MISMATCH') else 'error'}


def parse_filename(filename):
    if not isinstance(filename, str) or len(filename) > 255 or any(ord(ch) < 32 or ch in '/\\' for ch in filename):
        raise ProofError('FILE_NAME_INVALID')
    stem = re.fullmatch(r'(.+)\(([1-9]|1[0-2])월\)\.(hwp|hwpx)', filename, re.I)
    if not stem or not stem[1].strip():
        raise ProofError('FILE_NAME_INVALID')
    return stem


def validate_snapshot(analysis):
    if not isinstance(analysis, dict):
        raise ProofError('WORKBOOK_VALIDATION_FAILED')
    stem = parse_filename(analysis.get('sourceFileName'))
    issues = []
    mentor, rows = analysis.get('mentorName'), analysis.get('rows')
    if not isinstance(mentor, str) or not 1 <= len(mentor.strip()) <= 100:
        issues.append(issue('WORKBOOK_VALIDATION_FAILED'))
    elif unicodedata.normalize('NFC', mentor.strip()) != unicodedata.normalize('NFC', stem[1].strip()):
        issues.append(issue('MENTOR_NAME_MISMATCH'))
    if analysis.get('outputFileName') != analysis['sourceFileName'].rsplit('.', 1)[0] + '.xls':
        issues.append(issue('FILE_NAME_INVALID'))
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_PREVIEW_ROWS:
        return issues + [issue('ACTIVITY_COUNT_EXCEEDED' if isinstance(rows, list) and len(rows) > 199 else 'WORKBOOK_VALIDATION_FAILED')]
    if len(rows) > 199:
        issues.append(issue('ACTIVITY_COUNT_EXCEEDED'))
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            issues.append(issue('WORKBOOK_VALIDATION_FAILED'))
            continue
        row_id = row.get('rowId')
        if not isinstance(row_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', row_id) or row_id in seen:
            issues.append(issue('WORKBOOK_VALIDATION_FAILED'))
        else:
            seen.add(row_id)
        day = row.get('date')
        try:
            if not isinstance(day, str) or not re.fullmatch(r'[0-9]{8}', day):
                raise ValueError
            datetime.strptime(day, '%Y%m%d')
        except ValueError:
            issues.append(issue('ACTIVITY_DATE_INVALID', row_id))
        else:
            if int(day[4:6]) != int(stem[2]):
                issues.append(issue('ACTIVITY_MONTH_MISMATCH', row_id))
        start, end, duration = (row.get(key) for key in ('startTime', 'endTime', 'duration'))
        try:
            if not all(isinstance(value, str) and re.fullmatch(r'[0-9]{4}', value) for value in (start, end, duration)):
                raise ValueError
            for value in (start, end):
                if int(value[:2]) > 23 or int(value[2:]) > 59:
                    raise ValueError
            minutes = int(duration[:2]) * 60 + int(duration[2:])
            if int(duration[2:]) > 59 or not 1 <= minutes <= 720 or duration != calc_duration(start, end):
                raise ValueError
        except ValueError:
            issues.append(issue('ACTIVITY_TIME_NOT_FOUND' if start is None and end is None else 'ACTIVITY_TIME_INVALID', row_id))
        content = row.get('content')
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 100 or row.get('origin') not in ('document', 'manual'):
            issues.append(issue('WORKBOOK_VALIDATION_FAILED', row_id))
    return issues


def parse_text(text, filename):
    parse_filename(filename)
    lines = [line.strip() for line in normalize_text(text).splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if re.fullmatch(r'활동\s*평가\s*[:：]?', line):
            lines = lines[:index]
            break
    try:
        mentor = extract_mentor_name('\n'.join(lines)).strip()
    except ValueError as exc:
        raise ProofError('MENTOR_NAME_NOT_FOUND') from exc
    if not 1 <= len(mentor) <= 100:
        raise ProofError('MENTOR_NAME_NOT_FOUND')
    matches = []
    for index, line in enumerate(lines):
        if match := CANDIDATE.match(line):
            matches.append((index, match))
            if len(matches) > MAX_PREVIEW_ROWS:
                raise ProofError('DOCUMENT_RESOURCE_LIMIT')
    if not matches:
        raise ProofError('ACTIVITY_NOT_FOUND')
    rows, issues = [], []
    for index, (line_index, candidate) in enumerate(matches):
        row_id = f'r{index + 1}'
        next_date = matches[index + 1][0] if index + 1 < len(matches) else len(lines)
        remainder = lines[line_index][candidate.end():].lstrip(' ]】)\t')
        area = '\n'.join([remainder, *lines[line_index + 1:min(line_index + 4, next_date)]]).strip()[:180]
        times = TIMES.match(area)
        row = {'rowId': row_id, 'date': None, 'startTime': None, 'endTime': None,
               'duration': None, 'content': '멘토링 활동', 'origin': 'document'}
        try:
            if not DATE.fullmatch(candidate['date']):
                raise ValueError
            row['date'] = to_yyyymmdd(candidate['date'])
        except ValueError:
            issues.append(issue('ACTIVITY_DATE_INVALID', row_id))
        if not times:
            code = 'ACTIVITY_TIME_INVALID' if re.match(r'^(?:활동시간\s*[:：]?\s*)?[\[【(]?\s*[0-9]+\s*[:시]', area) else 'ACTIVITY_TIME_NOT_FOUND'
            issues.append(issue(code, row_id))
        else:
            try:
                row['startTime'], row['endTime'] = to_hhmm(times[1]), to_hhmm(times[2])
                row['duration'] = calc_duration(row['startTime'], row['endTime'])
            except ValueError:
                issues.append(issue('ACTIVITY_TIME_INVALID', row_id))
        rows.append(row)
    result = {'mentorName': mentor, 'sourceFileName': filename,
              'outputFileName': filename.rsplit('.', 1)[0] + '.xls', 'rows': rows}
    # Token diagnostics take precedence over the generic missing-field diagnostic.
    diagnosed = {r for item in issues for r in item['rowIds']}
    for item in validate_snapshot(result):
        if item['code'] == 'ACTIVITY_TIME_NOT_FOUND' and any(r in diagnosed for r in item['rowIds']):
            continue
        if item not in issues:
            issues.append(item)
    invalid = {r for i in issues if i['severity'] == 'error' for r in i['rowIds']}
    return {**result, 'issues': issues,
            'counts': {'candidateCount': len(rows), 'validRowCount': len(rows) - len(invalid), 'invalidRowCount': len(invalid)},
            'canCreate': not issues}


def analyze(filename, stream):
    signature = stream.read(8)
    stream.seek(0)
    if filename.lower().endswith('.hwpx'):
        if not signature.startswith(b'PK'):
            raise ProofError('FILE_SIGNATURE_MISMATCH')
        text, body_size = read_hwpx(stream)
    elif filename.lower().endswith('.hwp'):
        if signature != b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
            raise ProofError('FILE_SIGNATURE_MISMATCH')
        text, body_size = read_hwp(stream)
    else:
        raise ProofError('FILE_TYPE_UNSUPPORTED')
    result = parse_text(text, filename)
    result['bodyBytes'] = body_size
    return result


def bridge_analyze(filename, size, callback):
    return json.dumps(analyze(filename, RangeFile(size, callback)), ensure_ascii=False)


def review_snapshot(analysis):
    if not isinstance(analysis, dict) or not isinstance(analysis.get('rows'), list):
        raise ProofError('WORKBOOK_VALIDATION_FAILED')
    if len(analysis['rows']) > MAX_PREVIEW_ROWS:
        raise ProofError('DOCUMENT_RESOURCE_LIMIT')
    known = {'MENTOR_NAME_MISMATCH', 'ACTIVITY_MONTH_MISMATCH', 'FILE_NAME_INVALID',
             'ACTIVITY_COUNT_EXCEEDED', 'ACTIVITY_DATE_INVALID', 'ACTIVITY_TIME_NOT_FOUND',
             'ACTIVITY_TIME_INVALID', 'WORKBOOK_VALIDATION_FAILED', 'ACTIVITY_OVERNIGHT'}
    previous = analysis.get('issues', [])
    if not isinstance(previous, list) or len(previous) > 1000 or any(
            not isinstance(item, dict) or item.get('code') not in known for item in previous):
        raise ProofError('WORKBOOK_VALIDATION_FAILED')
    result = {key: deepcopy(analysis.get(key)) for key in
              ('mentorName', 'sourceFileName', 'outputFileName', 'rows')}
    issues = validate_snapshot(result)
    blocking = bool(issues)
    invalid_times = {row_id for item in issues if item['code'] in
                     ('ACTIVITY_TIME_NOT_FOUND', 'ACTIVITY_TIME_INVALID', 'WORKBOOK_VALIDATION_FAILED')
                     for row_id in item['rowIds']}
    for row in result['rows'] if 1 <= len(result['rows']) <= 199 else []:
        if (isinstance(row, dict) and isinstance(row.get('rowId'), str) and
                re.fullmatch(r'[A-Za-z0-9_-]{1,64}', row['rowId']) and row['rowId'] not in invalid_times and
                all(isinstance(row.get(key), str) and re.fullmatch(r'[0-9]{4}', row[key])
                    for key in ('startTime', 'endTime')) and row['endTime'] < row['startTime']):
            issues.append({'code': 'ACTIVITY_OVERNIGHT', 'rowIds': [row['rowId']], 'severity': 'warning'})
    invalid = {row_id for item in issues if item['severity'] == 'error' for row_id in item['rowIds']}
    return {**result, 'issues': issues, 'canCreate': not blocking,
            'counts': {'candidateCount': len(result['rows']), 'validRowCount': len(result['rows']) - len(invalid), 'invalidRowCount': len(invalid)}}


def bridge_review(analysis):
    return json.dumps(review_snapshot(json.loads(analysis)), ensure_ascii=False)


def comparison_snapshot(analysis):
    codes = {item['code'] for item in validate_snapshot(analysis)}
    mismatches = [code for code in ('MENTOR_NAME_MISMATCH', 'ACTIVITY_MONTH_MISMATCH') if code in codes]
    if not mismatches:
        return None
    return {'version': 1, 'sourceFileName': analysis['sourceFileName'],
            'outputFileName': analysis['outputFileName'], 'mentorName': analysis['mentorName'],
            'dates': [{'rowId': row['rowId'], 'date': row['date']} for row in analysis['rows']],
            'codes': mismatches}


def create_workbook(template, analysis, personal, confirmation=None):
    reviewed = review_snapshot(analysis)
    if any(item['code'] not in ('MENTOR_NAME_MISMATCH', 'ACTIVITY_MONTH_MISMATCH', 'ACTIVITY_OVERNIGHT')
           or item['severity'] != 'warning' for item in reviewed['issues']):
        raise ProofError('WORKBOOK_VALIDATION_FAILED')
    expected = comparison_snapshot(reviewed)
    if expected is not None and (not isinstance(confirmation, dict) or confirmation != expected):
        raise ProofError('CONFIRMATION_REQUIRED')
    rows = analysis['rows']
    if not isinstance(personal, dict) or not isinstance(personal.get('birth6'), str) or not re.fullmatch(r'[0-9]{6}', personal['birth6']):
        raise ProofError('PERSONAL_INFO_INVALID')
    for key, maximum in (('portalId', 100), ('affiliation', 50)):
        if not isinstance(personal.get(key), str) or not 1 <= len(personal[key].strip()) <= maximum:
            raise ProofError('PERSONAL_INFO_INVALID')
    book = xlrd.open_workbook(file_contents=template, formatting_info=True)
    original = book.sheet_by_name(TARGET)
    writer = TemplateWriter()
    process(XLRDReader(book, 'template.xls'), writer)
    output = writer.output[0][1]
    sheet = output.get_sheet(book.sheet_names().index(TARGET))
    sheet.merged_ranges[:] = [m for m in sheet.merged_ranges if not (m[0] >= 1 and m[2] < 10)]
    note_start, note_height = 7, 18
    normal_style = writer.style_list[book.style_name_map['Normal'][1]]
    activity_style = deepcopy(normal_style)
    activity_style.alignment.horz = xlwt.Alignment.HORZ_CENTER
    activity_style.alignment.vert = xlwt.Alignment.VERT_CENTER
    for r in range(1, 200):
        copy_row_height(sheet, r, original, r)
        for c in range(10):
            sheet.write(r, c, None, normal_style)
    ordered = sorted(rows, key=lambda r: (r['date'], r['startTime']))
    for r, row in enumerate(ordered, 1):
        values = [analysis['mentorName'], personal['birth6'], personal['portalId'].strip(), '0303',
                  row['content'], row['date'], row['startTime'], row['duration'], 'S_150369', personal['affiliation'].strip()]
        for c, value in enumerate(values):
            sheet.write(r, c, str(value), activity_style)
    note_target = len(rows) + 2
    for r in range(note_height):
        source_row = note_start + r
        copy_row_height(sheet, note_target + r, original, source_row)
        for c in range(10):
            style = writer.style_list[original.cell_xf_index(source_row, c)]
            copy_template_cell(sheet, note_target + r, c, book, original, source_row, c, style)
    for rlo, rhi, clo, chi in original.merged_cells:
        if rlo >= note_start:
            style = writer.style_list[original.cell_xf_index(rlo, clo)]
            sheet.write_merge(note_target + rlo - note_start, note_target + rhi - note_start - 1,
                              clo, chi - 1, original.cell_value(rlo, clo), style)
            copy_template_cell(sheet, note_target + rlo - note_start, clo, book, original, rlo, clo, style)
    buffer = io.BytesIO()
    output.save(buffer)
    data = buffer.getvalue()
    reopened = xlrd.open_workbook(file_contents=data, formatting_info=True)
    checked = reopened.sheet_by_name(TARGET)
    if reopened.sheet_names() != book.sheet_names() or checked.cell_value(note_target, 0) != original.cell_value(note_start, 0):
        raise ProofError('WORKBOOK_VALIDATION_FAILED')
    for r, row in enumerate(ordered, 1):
        for c in range(10):
            cell = checked.cell(r, c)
            xf = reopened.xf_list[cell.xf_index]
            if cell.ctype != xlrd.XL_CELL_TEXT or xf.alignment.hor_align != 2 or xf.alignment.vert_align != 1:
                raise ProofError('WORKBOOK_VALIDATION_FAILED')
        if checked.cell_value(r, 5) != row['date'] or checked.cell_value(r, 7) != row['duration']:
            raise ProofError('WORKBOOK_VALIDATION_FAILED')
    return data


def bridge_generate(template, analysis, personal, confirmation='null'):
    return create_workbook(bytes(template.to_py()), json.loads(analysis), json.loads(personal), json.loads(confirmation))
