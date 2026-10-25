"""Keep the template's Normal style when copying through xlutils/xlwt."""

import xlwt
import xlrd
from xlutils.filter import XLWTWriter


STYLE_FIELDS = {
    'font': ('name', 'height', 'bold', 'italic', 'struck_out', 'outline', 'shadow',
             'colour_index', 'escapement', 'underline', 'family', 'charset'),
    'alignment': ('horz', 'vert', 'dire', 'rota', 'wrap', 'shri', 'inde', 'merg'),
    'borders': ('left', 'right', 'top', 'bottom', 'diag', 'left_colour', 'right_colour',
                'top_colour', 'bottom_colour', 'diag_colour', 'need_diag1', 'need_diag2'),
    'pattern': ('pattern', 'pattern_fore_colour', 'pattern_back_colour'),
    'protection': ('cell_locked', 'formula_hidden'),
}


def copy_row_height(sheet, row, source, source_row):
    info = source.rowinfo_map.get(source_row)
    height = info.height if info else source.default_row_height
    if height is None:
        return
    target = sheet.row(row)
    target.height = height
    target.has_default_height = info.has_default_height if info else False
    target.height_mismatch = info.height_mismatch if info else source.default_row_height_mismatch


def rich_text_parts(book, sheet, row, column):
    runs = sheet.rich_text_runlist_map.get((row, column))
    if not runs:
        return None
    text = sheet.cell_value(row, column).encode('utf-16le')
    parts = []
    if runs[0][0]:
        parts.append(text[:runs[0][0] * 2].decode('utf-16le'))
    for index, (start, font_index) in enumerate(runs):
        end = runs[index + 1][0] if index + 1 < len(runs) else len(text) // 2
        if not 0 <= start <= end <= len(text) // 2:
            raise ValueError('Invalid template rich text offsets')
        if start == end:
            continue
        source = book.font_list[font_index]
        font = xlwt.Font()
        for field in STYLE_FIELDS['font']:
            attribute = {'underline': 'underline_type', 'charset': 'character_set'}.get(field, field)
            setattr(font, field, getattr(source, attribute))
        parts.append((text[start * 2:end * 2].decode('utf-16le'), font))
    return parts


def copy_template_cell(target, target_row, target_column, book, source, row, column, style):
    parts = rich_text_parts(book, source, row, column)
    if parts:
        target.write_rich_text(target_row, target_column, parts, style)
    else:
        target.write(target_row, target_column, source.cell_value(row, column), style)


class TemplateWriter(XLWTWriter):
    def workbook(self, rdbook, wtbook_name):
        super().workbook(rdbook, wtbook_name)
        normal_index = rdbook.style_name_map['Normal'][1]
        normal = self.style_list[normal_index]
        if normal.num_format_str != 'General':
            raise ValueError('Unsupported template Normal number format')
        # Without font deduplication the public default_style keeps its own font
        # record, so updating it in place also preserves Excel's column metrics.
        self.wtbook = xlwt.Workbook(style_compression=0)
        self.wtbook.dates_1904 = rdbook.datemode
        for group, fields in STYLE_FIELDS.items():
            source = getattr(normal, group)
            target = getattr(self.wtbook.default_style, group)
            for field in fields:
                setattr(target, field, getattr(source, field))
        # Excel also derives Normal/column metrics from FONT 0. xlwt 1.3.0 has
        # no public setter for this record; keep the compatibility access here.
        font_zero = next(font for font, index in self.wtbook._Workbook__styles._font_id2x.items() if index == 0)
        for field in STYLE_FIELDS['font']:
            setattr(font_zero, field, getattr(normal.font, field))

    def sheet(self, rdsheet, wtsheet_name):
        super().sheet(rdsheet, wtsheet_name)
        # These match the pinned template. Do not inject xlwt's page/file labels.
        self.wtsheet.header_str = b''
        self.wtsheet.footer_str = b''
        self.wtsheet.print_centered_horz = False
        self.wtsheet.print_centered_vert = False

    def cell(self, rdrowx, rdcolx, wtrowx, wtcolx):
        super().cell(rdrowx, rdcolx, wtrowx, wtcolx)
        if self.rdsheet.cell_type(rdrowx, rdcolx) != xlrd.XL_CELL_TEXT:
            return
        if (rdrowx, rdcolx) in self.merged_cell_already_set and (rdrowx, rdcolx) not in self.merged_cell_top_left_map:
            return
        if (rdrowx, rdcolx) in self.rdsheet.rich_text_runlist_map:
            style = self.style_list[self.rdsheet.cell_xf_index(rdrowx, rdcolx)]
            copy_template_cell(self.wtsheet, wtrowx, wtcolx, self.rdbook, self.rdsheet, rdrowx, rdcolx, style)
