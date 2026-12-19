# Kế hoạch tăng tốc xuất Excel Daily Summary

Mốc rà soát `a26f64e`. Đợt đầu thay cách dựng và lưu `.xlsx`. Giữ nguyên cách truy vấn và tính công của Excel, ba sheet, ba chế độ `time`, `hours`, `both` và hợp đồng xuất, hủy, tải xuống hiện hành. Chưa cần thay schema, thêm chỉ mục hoặc dùng dữ liệu lưu sẵn của Daily Summary web cho Excel.

## 1. Ghi lại đường cơ sở

| Phép đo đã có | Kết quả |
| --- | ---: |
| Xuất 1 ngày, `both`, dữ liệu thật qua hàm xử lý | 2,6 giây |
| Xuất tháng 11/2026, `both`, dữ liệu thật qua hàm xử lý | 35,0 giây |
| Đến lúc bắt đầu dựng sheet đầu trong lần xuất tháng | 5,4 giây |
| Dựng và định dạng workbook, từ sheet đầu đến lúc bắt đầu lưu | 13,0 giây |
| Lưu và hoàn tất tệp trong lần xuất tháng | 16,6 giây |
| Workbook mẫu 1,09 triệu ô, phần dựng và lưu, `openpyxl` | 23,3 giây |
| Cùng workbook mẫu, `XlsxWriter` ghi tuần tự | 11,3 giây |

Mục tiêu đợt đầu là **khoảng 20–25 giây cho kỳ tháng đại diện**, cần xác nhận bằng A/B cùng dữ liệu và môi trường. 35 giây là một lần đo thực tế trước đây. Số 23,3 và 11,3 giây chỉ đo phần ghi tệp trên dữ liệu mẫu. Chế độ ghi tuần tự chuyển một phần công việc từ bước lưu sang bước ghi hàng, nên lấy tổng thời gian làm chỉ số chính.

- Chốt commit, phiên bản Python, tập dữ liệu cố định, số Employee, số ngày, số dòng/ô từng sheet, chế độ xuất và ổ chứa tệp tạm. Dùng SQL Server staging có dữ liệu đại diện. Dùng SQLite cô lập cho kiểm thử chức năng. Tệp kết quả và số liệu so theo ô nằm ngoài repo.
- Đo riêng SQL, chuẩn bị kết quả chấm công, dựng từng sheet, hoàn tất ZIP, kích thước `.xlsx`, đỉnh RAM và dung lượng tệp tạm. Ghi cả thời gian từ nhận job tới `ready` qua API. Thử tối thiểu 5 cặp A/B tháng sau lượt làm nóng, luân phiên thứ tự cũ/mới. Thêm kỳ một ngày, một tuần và 31 ngày. Chỉ công bố p95 nếu có đủ mẫu để số đo có ý nghĩa.

## 2. Tách cách tạo hàng khỏi cách ghi tệp

1. Bắt đầu tại [export_service.py](../../../backend/src/features/daily_summary/export_service.py). Giữ nguyên truy vấn, nhật ký nghỉ trưa, `calculate_day`, cách xử lý Employee đã rời Attendance Machine và các tổng ngày công, phép, tăng ca. Trích phần tạo tiêu đề và hàng cho từng sheet để writer cũ và writer thử nghiệm nhận cùng dữ liệu. Không tạo thêm một ma trận toàn workbook trong RAM.
2. Đổi sheet **Attendance Export** sang tạo một khối hàng nhỏ cho từng Employee. Mỗi hàng gồm cột thông tin, chỉ số, các ngày và ghi chú. Lấy `_sheet1_indicators` và `_sheet1_values` làm nguồn hiện có cho ba chế độ. Tính các giá trị theo ngày một lần rồi điền đủ hàng của người đó. Ghi tuần tự theo thứ tự hàng. Ghi chú nằm ở hàng đầu, các hàng sau giữ ô trống có định dạng như hiện tại.
3. Với **Thông tin chi tiết**, giữ thứ tự Employee/ngày và các cột giờ trưa, ca, phút đi muộn/về sớm, tăng ca, ghi chú. Với **Bảng công**, tái dùng cách tính tổng kỳ hiện tại. Phát từng hàng thay cho vòng gọi `.cell(...).style` cho cả hai sheet. [Cấu trúc cột và hàm tính đầu ra](../../../backend/src/features/daily_summary/export_service.py:20).
4. So đầu ra của nhánh `openpyxl` sau khi tách phần tạo hàng với commit gốc trước khi đưa writer mới vào. Đây là mốc giúp phân biệt lỗi chuyển cách tổ chức hàng với khác biệt của thư viện ghi Excel.

## 3. Thêm writer XlsxWriter và giữ vòng đời job

- Dùng `XlsxWriter` đã được khóa phiên bản trong `pyproject.toml`. Tạo hai format tái sử dụng cho tiêu đề và dữ liệu, ghi `write_row` với `constant_memory=True`. Đọc tối đa 20 hàng đầu trong lúc phát hàng để suy ra độ rộng cột như hiện tại. Kiểm tra độ rộng hiển thị vì đơn vị được lưu có thể khác giữa hai thư viện. Không cần đọc lại ô đã ghi. [Ghi tuần tự và bộ nhớ của XlsxWriter](https://xlsxwriter.readthedocs.io/working_with_memory.html), [API `write_row`](https://xlsxwriter.readthedocs.io/worksheet.html#worksheet-write-row).
- Dùng đúng kiểu ô. Mã có số 0 đầu và mã Hanvon dài là văn bản. Giữ số giờ, phút và tổng ở kiểu số. Phân biệt `0`, dấu `-` và ô để trống theo đầu ra hiện tại. Ghi trường văn bản nghiệp vụ dưới dạng văn bản để tránh tự chuyển thành công thức, số hoặc hyperlink. Kiểm tra các kiểu ô đang tồn tại trước khi chuyển và ghi rõ mọi khác biệt có chủ đích. Kiểm tra mã trả về của thao tác ghi để phát hiện dòng/cột vượt giới hạn hoặc trường bị cắt. [Tùy chọn workbook và thư mục tạm](https://xlsxwriter.readthedocs.io/workbook.html).
- Dùng thư mục tạm riêng cho dữ liệu trung gian của mỗi job và giữ file kết quả theo cơ chế `ExportJobs`. Với Windows, giải phóng handle trước khi bàn giao hoặc dọn tệp. Chỉ gọi công bố `ready` sau khi writer đóng thành công, checkpoint sau đóng đã qua và tài nguyên cần thiết đã được dọn.
- Giữ checkpoint trong ba sheet, trước và sau khi đóng workbook. Khi hủy trong lúc đang ghi, ngừng phát hàng ở checkpoint tiếp theo. Khi thao tác đóng/nén đã chạy, giữ `cancelling` đến khi nó kết thúc. Không công bố tệp của job đã hủy. Khi đóng tệp lỗi, hết dung lượng hoặc không ghi được vào thư mục tạm, báo `failed`, giải phóng slot và dọn tệp theo cơ chế hiện hành. Giữ job ID, tải một lần, TTL và tên file theo kỳ. [Hợp đồng vòng đời](../../../docs/agents/daily-summary-export-lifecycle.md).

## 4. Kiểm thử và nghiệm thu

| Hạng mục | Cách xác nhận |
| --- | --- |
| Giá trị và bố cục workbook | Xuất từ hai writer bằng cùng fixture. Đọc lại bằng `openpyxl` và so tên/thứ tự ba sheet, số dòng/cột, tiêu đề, thứ tự Employee/ngày, giá trị và kiểu ô, định dạng số. So viền, màu, font, căn giữa, wrap và độ rộng hiển thị. Chỉ cho phép khác biệt ở cách mã hóa nội bộ `.xlsx` của thư viện. |
| Quy tắc chấm công | Mở rộng fixture hiện có cho `time`, `hours`, `both`, ca qua nửa đêm, ca 12 giờ, lượt trưa, thiếu lượt, nghỉ phép, Employee đã rời Attendance Machine và ngày không có Raw Log. So tổng kỳ, bao gồm số phút và các cột tăng ca. |
| Vòng đời tác vụ | Kiểm tra qua API và trình duyệt. Hủy trong lúc ghi, trong lúc hoàn tất tệp và ngay trước khi sẵn sàng. Giả lập lỗi ghi/đóng hoặc tệp bị mất. Xác nhận trạng thái, khả năng tải và giải phóng slot. Các test hiện chặn `Workbook.save`; chuyển điểm kiểm soát I/O sang thao tác hoàn tất tệp của writer đang được thử. |
| Tải và tài nguyên | Chạy A/B trên cùng kỳ tháng, mục tiêu trung vị khoảng 25 giây trở xuống và giảm gần 30% trở lên so với baseline cùng môi trường. Báo thêm RAM và dung lượng tệp tạm. Kỳ ngắn và màn hình đọc dữ liệu trong lúc một job chạy cần được đo lại để phát hiện hồi quy. |

Chạy `uv run pytest backend/tests`, rồi `npm run test:e2e -- daily-summary-export.spec.js` ở `frontend`. Đối chiếu một file thật mở được bằng Excel và thử luồng nhập tiếp nếu có công cụ downstream sử dụng file này. Dùng các bộ kiểm thử sẵn có về [nội dung](../../../backend/tests/test_daily_summary_output.py), [style](../../../backend/tests/test_daily_summary_export.py) và [vòng đời](../../../backend/tests/test_daily_summary_export_lifecycle.py).

## 5. Bàn giao, phát hành và bước tiếp theo

| Đợt | Bàn giao | Ước lượng |
| --- | --- | ---: |
| A | Baseline có tách giai đoạn và bộ file đối chiếu | 0,5 ngày công |
| B | Tạo hàng cho ba sheet, đưa writer mới qua cùng vòng đời job | 1–1,5 ngày công |
| C | Đối chiếu định dạng, kiểm tra hủy/lỗi và chạy A/B staging | 0,5–1 ngày công |

- Dự kiến cấu hình `DAILY_SUMMARY_EXPORT_WRITER=openpyxl|xlsxwriter`, mặc định `openpyxl` khi phát hành code lần đầu. Bật `xlsxwriter` trên staging, sau đó production khi số liệu và vòng đời đạt. Kiểm tra một export thật sau phát hành và theo dõi thời gian, lỗi ghi, ổ tạm. Khi quay lui, đổi lại `openpyxl` và khởi động lại dịch vụ theo quy trình phát hành, tránh thời điểm còn job đang xuất. Hai nhánh dùng cùng dữ liệu và hợp đồng API.
- Chỉ làm đợt dưới 20 giây nếu số đo sau thay writer cho thấy phần đọc, chuẩn bị hoặc dựng hàng còn đủ lớn. Đo riêng trước khi thay truy vấn. Ưu tiên bỏ phép tính lặp và giảm dữ liệu trung gian. Đánh giá dữ liệu lưu sẵn cho Excel thành đề xuất riêng vì chế độ Excel còn khác ở tập Employee đã rời máy, cách tính kỳ và ghi chú. Giữ mọi thay đổi tính công sau một vòng đối chiếu độc lập.

## Kết quả đo cục bộ

Chạy worker Windows đọc SQL Server ở chế độ `both` và đo đến khi job `ready`. Mỗi ô thời gian dưới đây là một lượt chạy. Đường cơ sở lần này dùng mã tại `a26f64e` và cùng máy đo với writer mới.

| Kỳ xuất | Đường cơ sở | XlsxWriter |
| --- | ---: | ---: |
| 25/11/2026 | 3,65 giây | 1,27 giây |
| 23–29/11/2026 | 13,75 giây | 4,03 giây |
| Tháng 11/2026 | 45,45 giây | 17,98 giây |
| Hoàn tất tệp tháng và dọn tài nguyên | 23,97 giây | 1,62 giây |
| Đỉnh working set của tiến trình khi xuất tháng | 644,8 MiB | 189,7 MiB |
| Đỉnh dung lượng tạm quan sát được khi xuất tháng | 39,7 MiB | 81,9 MiB |
| Kích thước XLSX tháng | 3.914 KiB | 3.738 KiB |

Nhánh `openpyxl` sau khi tách phần dựng hàng xuất tháng trong 47,15 giây ở lần đo này. Với XlsxWriter, riêng dựng sheet chi tiết mất 8,33 giây và là phần lâu nhất.

Đối chiếu tệp tháng với đường cơ sở trên 1.129.740 ô thuộc ba sheet. Giá trị và kiểu ô có dữ liệu trùng khớp ở cả hai writer sau khi tách phần dựng hàng. XlsxWriter cũng khớp ở kỳ ngày và tuần. Bộ kiểm thử API đối chiếu thêm định dạng ở cả ba chế độ xuất.

Một phép thử chuỗi riêng cho thấy khi ô chứa ký tự CR hoặc văn bản như `_x000A_`, trình đọc openpyxl có thể trả về mã thoát trong chuỗi do XlsxWriter ghi. Ba kỳ dữ liệu thật đã đối chiếu đều khớp. Nếu có công cụ nhập tệp dựa trên openpyxl, thêm các chuỗi này vào phép thử nhập trên staging.

Giữ `openpyxl` mặc định. Đợt nghiệm thu staging còn cần lặp A/B, kiểm tra tải khi có người dùng và mở tệp bằng Microsoft Excel.
