# Kế hoạch cải thiện tìm Employee

Mốc rà soát `0896676`. Tiếp nối mục 3 của đợt tối ưu truy vấn: làm nhanh tra cứu theo mã và tên trên **Employees**, **Raw Logs lịch sử** và **Daily Summary**. Daily Summary trên production đã dùng dữ liệu lưu sẵn khi kỳ báo cáo sẵn sàng, nhưng mọi yêu cầu có từ khóa Employee vẫn chuyển sang tính lại từ nguồn. Ưu tiên mở đường đọc lưu sẵn cho tìm kiếm trước khi cân nhắc thêm cấu trúc dữ liệu phục vụ tìm tên.

## 1. Chốt hành vi và đo mốc ban đầu

- Ghi bộ kết quả đối chiếu qua `GET /api/employees`, `GET /api/employees/export`, `GET /api/logs`, `GET /api/daily-summary` và thao tác mở chi tiết từ Daily Summary. Giữ hợp đồng phân trang của từng API, thứ tự hiện hành và tập bản ghi mà bộ lọc ngày, máy, ca, phòng ban hoặc trạng thái trả về. Tên giống nhau có thể thuộc nhiều Employee. Ưu tiên kết quả theo mã bằng chế độ tìm riêng, không tự đổi chế độ dựa trên hình dạng từ khóa.
- Chốt phạm vi nguồn. Employees và file Excel của màn hình Employees tìm trong Employee Local Registry. Raw Logs và Daily Summary còn dùng Employee Metadata làm nguồn đối chiếu tên/mã. Raw Logs và lịch ca vẫn cần tìm được bằng mã ngay cả khi chưa có hồ sơ. Tìm nhiều từ hiện yêu cầu mọi từ khớp trong cùng một bản ghi của một nguồn, nhưng mỗi từ có thể khớp một cột khác nhau. Không gộp từ khớp giữa Registry và Metadata thành một kết quả. Tên hiển thị vẫn theo ưu tiên hiện hành. [Helper hiện tại](../../../backend/src/features/employees/registry_service.py:177) · [Truy vấn Daily Summary](../../../backend/src/features/daily_summary/report_query.py:196).
- Trên bản sao SQL Server có dữ liệu đại diện, đo trang đầu và trang sâu của khoảng 1/7/31 ngày. Ma trận có mã duy nhất, tiền tố phổ biến, tên tiếng Việt có dấu/không dấu, từ khóa không có kết quả, tên trùng, tìm kết hợp ca hoặc đi muộn. Ghi trung vị, p95, logical reads, số dòng ứng viên và actual execution plan. Tách phép đo truy vấn danh sách khỏi tác vụ xác minh Employee nền. Ghi `X-Daily-Summary-Source` để biết yêu cầu dùng luồng trực tiếp hay lưu sẵn.
- Kiểm kê kiểu dữ liệu, collation và khóa chỉ mục của `employee_id` và `full_emp_id` trên SQL Server thực tế và SQLite. Model đã khai báo `full_emp_id` có chỉ mục. Xem danh mục DB trước khi tạo thêm. Xác minh A/a, `Đ`/`D`, tên dạng Unicode tổ hợp, tên tiếng Trung và cách SQLite xử lý chữ có dấu. SQLite mặc định chỉ bỏ qua hoa/thường với ASCII trong `LIKE`, nên kiểm thử hai môi trường riêng cho chế độ tìm tên hiện hành. [Model](../../../backend/src/database.py:50) · [SQLite LIKE](https://www.sqlite.org/lang_expr.html#the_like_glob_regexp_match_and_extract_operators).

## 2. Bổ sung tìm đúng mã và tìm đầu mã

Thêm tham số tùy chọn `search_mode`. Employees tiếp tục nhận từ khóa qua `search`. Raw Logs và Daily Summary tiếp tục nhận qua `employee_id`. Các caller cũ không truyền mode mặc định dùng `contains`.

| Giá trị | Giao diện | Hành vi |
| --- | --- | --- |
| `contains` | Tên hoặc mã | Dùng bộ quy tắc chứa chuỗi đang có, bao gồm cách tách từ. Ghi nhận hành vi hiện có với `%`, `_` và `[` trên hai hệ DB trước khi quyết định sửa riêng. |
| `exact_id` | Mã chính xác | So khớp toàn bộ mã Attendance Machine hoặc mã đầy đủ. Bỏ khoảng trắng ngoài, giữ số 0 đầu và ký tự bên trong. `00123` khác `123`. |
| `id_prefix` | Mã bắt đầu bằng | So khớp đầu chuỗi ở hai trường mã. `%`, `_`, `[` và ký tự escape trong đầu vào được hiểu theo nghĩa ký tự thường. |

1. Tạo một bộ dựng điều kiện tìm theo mode dùng chung trong feature Employees. Truyền phạm vi nguồn rõ ràng từ caller. `exact_id` dùng phép `=` với tham số có kiểu cùng cột. `id_prefix` dùng pattern đã escape và bind với `%` ở cuối. Tránh `CAST` mã sang số, `LOWER`/`TRIM` lên cột ở luồng nhanh và ép `employee_id` cột `VARCHAR` sang Unicode do bind sai kiểu. Xác minh thực tế qua plan và các fixture mã có chữ hoa/thường. Nếu có chênh do collation trên các dạng mã hợp lệ, quyết định quy tắc mã chung và đánh giá khóa tìm chuẩn hóa có chỉ mục trước khi phát hành hai mode mới. [SQL Server LIKE](https://learn.microsoft.com/en-us/sql/t-sql/language-elements/like-transact-sql) · [Thiết kế chỉ mục SQL Server](https://learn.microsoft.com/en-us/sql/relational-databases/sql-server-index-design-guide) · [Điều kiện tối ưu LIKE của SQLite](https://www.sqlite.org/optoverview.html#the_like_optimization).
2. Giải mã đầy đủ thành tập mã Employee ở SQL, hợp nhất và loại trùng theo mã Employee. Giữ nhánh so mã trực tiếp ở Raw Logs và lịch ca để bao phủ mã chưa có hồ sơ. Nếu một mã đầy đủ trùng với mã máy của Employee khác, tìm đúng mã trả tất cả Employee khớp. Khi từ khóa rỗng, xử lý như bỏ bộ lọc. Giữ truy vấn dạng tập trong DB để tránh tải danh sách ID lớn vào Python hoặc vượt giới hạn bind của SQL Server.
3. Bắt đầu ở Employees và Raw Logs lịch sử. File Excel Employees dùng cùng mode và bộ lọc đã áp dụng trong danh sách. Phần tra lần chấm gần nhất trong file Excel hiện nhóm toàn bộ Raw Logs. Đo với file có lọc và đưa tập Employee xuất vào truy vấn đó nếu phần này vẫn chiếm phần lớn thời gian. Giữ các cột và giá trị file hiện hành. [Export Employees](../../../backend/src/features/employees/service.py:65).
4. Thêm bộ chọn ba mode ngay cạnh ô tìm hiện tại, dùng tiếng Việt, Anh và Trung. Giữ debounce đang có, hỗ trợ Enter áp dụng ngay, bỏ qua phím Enter khi IME còn đang ghép chữ, hủy request cũ và chỉ nhận phản hồi mới nhất ở Employees và Raw Logs. Daily Summary đã hủy request nên tái dùng hành vi đó. Khi đổi từ khóa/mode, về trang đầu một lần. URL xuất dùng bộ lọc đã áp dụng để tránh lệch với kết quả đang xem. Giữ ô lọc Live Mode theo dữ liệu WebSocket của phiên hiện tại trong đợt này và kiểm tra việc chuyển giữa lịch sử và Live.

## 3. Đọc Daily Summary lưu sẵn khi tìm Employee

1. Tạo tập ID khớp trong DB bằng chính bộ điều kiện đã dùng cho truy vấn trực tiếp. Đưa điều kiện vào cả hai đường đọc. Với đường trực tiếp, áp dụng ở Raw Logs, lịch ca và ngày sinh từ Registry trước khi tổng hợp như hiện nay. Với đường lưu sẵn, áp dụng trước đếm, sắp xếp và lấy trang. Các từ khóa ngoài khả năng của đường mới hoặc kỳ có ngày chưa sẵn sàng tiếp tục dùng toàn bộ truy vấn trực tiếp. [Điều kiện chọn đường đọc](../../../backend/src/features/daily_summary/router.py:84) · [Truy vấn dữ liệu lưu sẵn](../../../backend/src/features/daily_summary/projection.py:108).
2. Đối chiếu đúng nguồn sinh dòng theo hai nhánh trong truy vấn cũ. Nếu mã nằm trong tập khớp từ Registry/Metadata, dùng những ngày được báo cáo của Employee, kể cả ngày vắng. Nếu chỉ khớp bởi mã trực tiếp, dùng những ngày có Raw Log hoặc lịch ca. Thử dùng `DailySummaryFacts.tap_count > 0` và `daily_shift_code IS NOT NULL` để nhận diện hai nguồn này mà tránh thay schema. `daily_shift_code` là mã lịch ca gốc. Ca hiệu lực có thể đến từ ca mặc định và không chứng minh có lịch ca. Nếu ma trận đối chiếu chỉ ra trường hợp hai trường hiện có không đủ phân biệt, tách phần lưu dấu nguồn thành migration riêng, tăng phiên bản phép tính và nạp lại theo runbook.
3. Mở chi tiết từ một dòng Daily Summary bằng tham số định danh chính xác mã của dòng đó. Giữ điều kiện theo ngày công và ca qua đêm, đồng thời kiểm thử hai mã như `E012` và `E0123` cùng ngày để chi tiết không lấy lượt chấm của Employee khác. Truyền đúng mode vào tác vụ xác minh Employee nền và đo riêng chi phí tác vụ này. Bộ lọc mới không được làm tăng phạm vi xác minh do vô tình chạy điều kiện chứa chuỗi.
4. Tạo cờ riêng cho tìm kiếm trên bảng lưu sẵn, theo thứ tự `off → shadow → on`. Trong `shadow`, so JSON cả trang và tổng kết quả trên cùng phiên bản dữ liệu, ghi số lần khớp/lệch và thời gian, không ghi tên hoặc mã tìm. Sau khi ca mã chính xác và tiền tố đạt, bật theo mode. Bật `contains` sau khi các phép so nhiều từ, Unicode, ký tự wildcard cũ và ngày sinh từ Registry đều đạt. Khi rollback, tắt riêng cờ tìm kiếm và giữ Daily Summary sản xuất đang dùng cho các yêu cầu không tìm Employee.

## 4. Chỉ mở rộng phần tìm tên khi phép đo cho thấy cần

- Giữ chi phí tìm chứa chuỗi trong tập Employee trước, rồi nối tập ID để lọc Raw Logs và Daily Summary. So plan của điều kiện `OR` hiện tại với hai nhánh tìm theo hồ sơ và theo mã trực tiếp có loại trùng. Đo cả từ khóa phổ biến để bảo vệ phân trang sâu. Ưu tiên điều chỉnh truy vấn này trước khi thêm bảng tìm kiếm hoặc cài dịch vụ mới.
- Nếu việc quét tên trên Employee Local Registry/Metadata vẫn chiếm phần lớn p95, thử khóa tên chuẩn hóa để thống nhất tìm có dấu/không dấu giữa hai DB. Xác định quy tắc với `Đ`, tổ hợp Unicode và tên tiếng Trung bằng fixture. Đồng bộ khóa trong cùng giao dịch khi nhập/sửa Employee, backfill theo lô và kiểm tra dữ liệu cũ. Khóa chuẩn hóa dùng cho tìm theo đầu từ hoặc đối sánh trên tập hồ sơ. Việc dùng `%chuỗi%` trên khóa này vẫn cần phép đo riêng.
- Full-text chỉ là phương án thử nếu nhu cầu tìm theo từ hoặc tiền tố từ được xác nhận và SQL Server mục tiêu hỗ trợ. Bộ tách từ ảnh hưởng tên tiếng Việt/Trung, và tìm theo từ khác với tìm chuỗi nằm giữa một mã hay tên. Chỉ xem xét thay hành vi tìm chứa chuỗi khi có bộ đối chiếu đã duyệt. [SQL Server Full-Text](https://learn.microsoft.com/en-us/sql/relational-databases/search/query-with-full-text-search).

## 5. Kiểm thử, nghiệm thu và trình tự bàn giao

- Khi triển khai, dùng kiểm thử qua API, file Excel và hành vi màn hình. Ma trận gồm `00123`/`123`, mã dài hơn giới hạn `INT`, mã trùng giữa hai trường, mã có `%`/`_`/`[`, mã chỉ có trong Raw Logs hoặc lịch ca, tên trùng, tên nhiều từ đảo thứ tự, tên tiếng Việt có dấu/không dấu, và tên tiếng Trung. Đối chiếu trang đầu, trang sau, trang ngoài phạm vi, tổng đếm, thứ tự và Excel theo cùng bộ lọc. Với Daily Summary, thêm ca qua nửa đêm, ngày có lịch nhưng không có lượt, ngày vắng sinh từ Registry, ca mặc định, Employee offboard hoặc quay lại, và cập nhật tên/mã sau khi bảng lưu sẵn đã được nạp. Xác nhận dirty day vẫn quay về luồng trực tiếp và phản hồi cũ không ghi đè bộ lọc mới.
- Chạy `uv run pytest backend/tests` và `npm run build` sau thay đổi UI. Kiểm tra MSSQL cùng phiên bản staging và SQLite. Mục tiêu đề xuất sau khi lấy baseline là 0 sai khác cho caller cũ ở mode mặc định, trang và tổng đếm khớp giữa hai đường Daily Summary, p95 tìm đúng mã giảm ít nhất 30% ở Raw Logs theo kỳ đại diện, p95 Daily Summary tìm kết hợp kỳ 31 ngày giảm ít nhất 50% khi bảng sẵn sàng và p95 tìm theo tên hiện hành tăng tối đa 10%. Kiểm tra thủ công với gõ nhanh, đóng/mở tab, Enter, xóa từ khóa và gõ IME. Giữ log theo mode, độ dài từ khóa, nguồn đọc, thời gian và lý do quay về để xác nhận lợi ích sau rollout.

| Đợt | Bàn giao | Ước lượng |
| --- | --- | --- |
| A | Ma trận tương thích, baseline và chọn cách so mã theo collation | 0,5–1 ngày công |
| B | Bộ điều kiện chung, `exact_id`/`id_prefix`, UI và Excel Employees, Raw Logs lịch sử | 1,5–2,5 ngày công |
| C | Daily Summary dùng dữ liệu lưu sẵn khi tìm, link chi tiết đúng mã, đối chiếu hai đường và cờ rollout | 2–3 ngày công |
| D | Đo lại staging, bật dần và kiểm tra rollback | 0,5–1 ngày công |

Tổng khoảng 4,5–7,5 ngày công, chưa gồm thử nghiệm mở rộng tìm tên hoặc chờ cửa sổ phát hành. Đợt B có thể bàn giao độc lập. Đợt C ưu tiên ca tìm có kỳ ngày và mã chính xác trước, rồi bật truy vấn tên sau khi đối chiếu đủ nguồn.

## Cấu hình triển khai

API hỗ trợ `search_mode=contains|exact_id|id_prefix`. Daily Summary dùng được các trường đã có trong `DailySummaryFacts` để xác định nguồn làm phát sinh dòng. Những ngày đã có dữ liệu sẵn sàng dùng được cho tìm kiếm ngay khi mở cờ.

1. Trên staging, giữ chế độ Daily Summary đang dùng và đặt `DAILY_SUMMARY_SEARCH_ROLLOUT=shadow`, `DAILY_SUMMARY_SEARCH_MODES=exact_id,id_prefix`. Chế độ `shadow` trả kết quả trực tiếp và lấy mẫu so sánh theo `DAILY_SUMMARY_SHADOW_SAMPLE`. Kiểm tra `X-Daily-Summary-Comparison` và log `Daily Summary comparison`.
2. Sau khi đối chiếu, đổi `DAILY_SUMMARY_SEARCH_ROLLOUT=on`. Thêm `contains` vào `DAILY_SUMMARY_SEARCH_MODES` sau khi kiểm tra bộ tìm tên nhiều từ và tiếng Việt/Trung. Xác nhận `X-Daily-Summary-Source: stored` khi kỳ đã sẵn sàng và `live` khi ngày đang chờ tính lại.
3. Khi quay lui phần tìm kiếm, đặt `DAILY_SUMMARY_SEARCH_ROLLOUT=off` rồi khởi động lại tiến trình. Đây cũng là mặc định. Danh sách vẫn hỗ trợ cả ba cách tìm qua truy vấn trực tiếp.

Phép đo chỉ đọc trên SQL Server thực tế, lấy trung vị 5 lần cho từng luồng ở kỳ tháng 11/2026. Kết quả JSON khớp trong các mẫu đo. Số liệu này dùng để kiểm tra hướng tối ưu trước khi đo p95 và tải đồng thời trên staging.

| Ca đo | Truy vấn hiện tại | Truy vấn mới |
| --- | ---: | ---: |
| Raw Logs, cùng một mã trong chế độ chứa và chính xác | 1.287,5 ms | 235,0 ms |
| Daily Summary, tìm đúng mã và lọc đi muộn | 145,2 ms | 57,1 ms |
| Daily Summary, tìm theo tên và lọc đi muộn | 1.320,7 ms | 70,4 ms |

Đo riêng phần lấy lượt chấm gần nhất cho Excel trên SQL Server. Trung vị 3 lần là 163,7 ms khi nhóm toàn bộ Raw Logs và 1,6 ms khi chỉ lấy một Employee. File lọc tối đa 500 Employee giới hạn truy vấn theo danh sách thực sự được xuất. File rỗng bỏ qua truy vấn này.
