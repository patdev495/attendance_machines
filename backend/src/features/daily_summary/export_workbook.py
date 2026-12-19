"""Write the formatted rows of a Daily Summary export."""

from contextlib import ExitStack, contextmanager
from tempfile import TemporaryDirectory
from traceback import clear_frames

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, NamedStyle, PatternFill, Side
from openpyxl.utils import get_column_letter
from xlsxwriter import Workbook as StreamingWorkbook


GRID_COLOR = "#B8C7D8"
HEADER_RULE_COLOR = "#587493"
HEADER_TEXT_COLOR = "#19334D"
HEADER_FILL_COLOR = "#E2EDF8"


class ExportSheet:
    def __init__(self, write_row, set_width):
        self._write_row = write_row
        self._set_width = set_width
        self._row = 0
        self._lengths = []

    def write_row(self, values):
        if self._row == 0:
            self._lengths = [0] * len(values)
        if self._row < 20:
            for column, value in enumerate(values):
                if value:
                    length = max(len(line) for line in str(value).split("\n"))
                    self._lengths[column] = max(self._lengths[column], length)
        self._write_row(self._row, values)
        self._row += 1

    def format_columns(self):
        for column, length in enumerate(self._lengths):
            self._set_width(column, min((length + 4) * 1.1, 60))


def _argb(color):
    return "FF" + color[1:]


class OpenpyxlExport:
    def __init__(self):
        self.workbook = Workbook()
        self.workbook.remove(self.workbook.active)
        grid = Side(style="thin", color=_argb(GRID_COLOR))
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        self.workbook.add_named_style(NamedStyle(
            name="Attendance Data", alignment=center,
            border=Border(left=grid, right=grid, top=grid, bottom=grid),
        ))
        self.workbook.add_named_style(NamedStyle(
            name="Attendance Header", alignment=center,
            border=Border(
                left=grid, right=grid, top=grid,
                bottom=Side(style="medium", color=_argb(HEADER_RULE_COLOR)),
            ),
            font=Font(bold=True, color=_argb(HEADER_TEXT_COLOR)),
            fill=PatternFill(fill_type="solid", fgColor=_argb(HEADER_FILL_COLOR)),
        ))

    def add_sheet(self, name):
        sheet = self.workbook.create_sheet(title=name)

        def write_row(row, values):
            style = "Attendance Header" if row == 0 else "Attendance Data"
            for column, value in enumerate(values, start=1):
                sheet.cell(row=row + 1, column=column, value=value).style = style

        def set_width(column, width):
            sheet.column_dimensions[get_column_letter(column + 1)].width = width

        return ExportSheet(write_row, set_width)

    def save(self, path):
        self.workbook.save(path)


def _write_text(sheet, row, column, text, cell_format):
    # An empty string is a styled blank in the original workbook.
    if not text:
        return sheet.write_blank(row, column, None, cell_format)
    return sheet.write_string(row, column, text, cell_format)


class XlsxWriterExport:
    def __init__(self, output, temp_dir):
        self.workbook = StreamingWorkbook(output, {
            "constant_memory": True,
            "tmpdir": temp_dir,
            "strings_to_formulas": False,
            "strings_to_urls": False,
            "strings_to_numbers": False,
        })
        grid = {
            "align": "center",
            "valign": "vcenter",
            "text_wrap": True,
            "border": 1,
            "border_color": GRID_COLOR,
        }
        self._data = self.workbook.add_format(grid)
        self._header = self.workbook.add_format({
            **grid,
            "bottom": 2,
            "bottom_color": HEADER_RULE_COLOR,
            "bold": True,
            "font_color": HEADER_TEXT_COLOR,
            "bg_color": HEADER_FILL_COLOR,
            "pattern": 1,
        })

    def add_sheet(self, name):
        sheet = self.workbook.add_worksheet(name)
        # Force all text, including strings shaped like array formulas, to stay text.
        sheet.add_write_handler(str, _write_text)

        def write_row(row, values):
            status = sheet.write_row(row, 0, values, self._header if row == 0 else self._data)
            if status:
                raise ValueError(f"Could not write row {row + 1} of {name} (XlsxWriter status {status})")

        def set_width(column, width):
            # XlsxWriter adds five pixels of Excel padding at seven pixels per character.
            sheet.set_column(column, column, width - 5 / 7)

        return ExportSheet(write_row, set_width)

    def save(self, path):
        try:
            self.workbook.close()
        except Exception as error:
            # Failed packaging can retain a ZipFile in XlsxWriter's traceback.
            # Release that archive while its output stream is still open.
            clear_frames(error.__traceback__)
            if error.__context__ is not None:
                clear_frames(error.__context__.__traceback__)
            raise

    def release_files(self):
        # XlsxWriter 3.2.9 has no abort API. On cancellation or packaging failure
        # release its XML handles before removing the temporary directory on Windows.
        with ExitStack() as handles:
            for resource in [self.workbook, *self.workbook.worksheets()]:
                if resource.fh is not None:
                    handles.callback(resource.fh.close)
            for sheet in self.workbook.worksheets():
                if sheet.row_data_fh is not None and sheet.row_data_fh is not sheet.fh:
                    handles.callback(sheet.row_data_fh.close)


@contextmanager
def open_workbook(writer, path):
    if writer == "openpyxl":
        workbook = OpenpyxlExport()
        try:
            yield workbook
        finally:
            workbook.workbook.close()
    elif writer == "xlsxwriter":
        with TemporaryDirectory(prefix="Attendance_Export_XML_") as temp_dir, path.open("wb") as output:
            workbook = XlsxWriterExport(output, temp_dir)
            try:
                yield workbook
            finally:
                workbook.release_files()
    else:
        raise ValueError(f"Unknown Daily Summary export writer: {writer!r}")


def save_workbook(workbook, path):
    workbook.save(path)
