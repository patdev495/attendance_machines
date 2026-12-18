# Kế hoạch tối ưu chỉ mục và Daily Summary

Mốc rà soát `7a98522`. Phạm vi gồm chỉ mục của Raw Logs và Daily Summary, sau đó là lưu sẵn kết quả tính theo Employee và ngày công cho API danh sách Daily Summary. Giữ hợp đồng API hiện hành, gồm bộ lọc, thứ tự, `total_count`, `total_pages`, chi tiết giờ trưa và cách biểu diễn đầu ra. Excel và API chi tiết tiếp tục đọc theo luồng hiện tại trong đợt này.

Hướng dẫn phát hành và hoàn tác nằm trong [RUNBOOK.md](RUNBOOK.md).

Phép đo trước đó trên bản sao SQLite demo có 32.443 Raw Log cho thấy truy vấn trang đầu theo thời gian giảm từ 11,97 ms xuống 0,056 ms sau khi thêm chỉ mục, còn lọc theo tháng giảm từ 3,21 ms xuống 1,38 ms. Hàm Daily Summary tháng mẫu trả 20 dòng trong 54 ms, còn lọc đi muộn mất 120 ms và tính 3.176 ứng viên. Dùng các số này để tái hiện điểm nghẽn. Chốt mục tiêu phát hành bằng số liệu SQL Server thử nghiệm.

## 1. Đo và chuẩn hóa triển khai chỉ mục

### 1.1 Thu đường cơ sở trên SQL Server thử nghiệm

- Ghi phiên bản, edition, compatibility level, số dòng, khoảng dữ liệu, mức tăng Raw Log, danh sách chỉ mục theo schema, thứ tự khóa và cột `INCLUDE`. Đối chiếu deployment và cấu hình hiện dùng. README ghi hỗ trợ SQL Server 2008+, nên kiểm tra phiên bản thực tế và khả năng tạo chỉ mục online trước khi chọn câu lệnh.
- Dùng bản sao có kích thước và phân bố dữ liệu đại diện. Chạy cùng bộ tham số trước và sau, tối thiểu 30 lần mỗi nhóm khi hệ thống ấm. Ghi trung vị, p95, logical reads, CPU, elapsed time, actual execution plan và thời gian API. Kiểm tra riêng tải đồng thời với ghi Raw Log trực tiếp và đồng bộ theo lô.
- Ca đo gồm trang đầu và trang sâu của Raw Logs, khoảng ngày 1/7/31 ngày, lọc theo máy, theo mã Employee, tìm tên, `COUNT`, truy vấn lịch ca theo ngày, truy vấn lượt nghỉ trưa, Daily Summary thông thường và có bộ lọc tính toán. Đo cả tải lần đầu mặc định của màn hình. Ghi riêng thời gian SQL và Python, cùng chi phí tác vụ xác minh Employee nền.

### 1.2 Thử chỉ mục theo hình dạng truy vấn

| Truy vấn | Chỉ mục ứng viên | Cách chọn |
| --- | --- | --- |
| Raw Logs mới nhất | `AttendanceLogs(attendance_time, id)` | Sắp xếp `attendance_time DESC, id DESC`. Kiểm tra index hiện có và khóa cụm trước khi thêm. Cân nhắc `INCLUDE` theo plan. |
| Raw Logs lọc theo ngày, đếm và đầu vào Daily Summary | `AttendanceLogs(attendance_date, …)` | Đo chỉ mục ngày hiện có trước. So với phương án `(attendance_date, attendance_time, id)` nếu cần. Khoảng lọc nhiều ngày vẫn có thể cần sort khi thứ tự chính là thời gian. |
| Raw Log của Employee và lượt nghỉ trưa | `AttendanceLogs(employee_id, attendance_time)` | Đo riêng với truy vấn dùng `IN (employee_ids)` và khoảng timestamp. Đối chiếu với chỉ mục đã có dạng `(employee_id, attendance_date, attendance_time)`. |
| Lịch ca đọc theo khoảng ngày | `EmployeeDailyShifts(work_date, employee_id)` | So với khóa chính bắt đầu bằng `employee_id`. Thử `INCLUDE (shift_code)` trên MSSQL nếu plan phát sinh lookup đáng kể. |
| Đồng bộ theo máy và ngày, lọc theo máy | Chỉ mục hiện có trong script trên `(machine_ip, attendance_date, employee_id, attendance_time)` | Giữ đường đọc khử trùng lặp. Chỉ thử chỉ mục thứ hai bắt đầu bằng `machine_ip` nếu plan đọc danh sách cho thấy lợi ích đủ bù chi phí ghi. |

### 1.3 Làm migration và triển khai

1. Dùng [apply_indexes.py](../../../backend/scripts/apply_indexes.py) làm điểm chạy chuẩn. Thêm chế độ kiểm kê và kiểm tra chỉ mục, tập lệnh MSSQL/SQLite, kết quả theo từng chỉ mục và mã thoát khác 0 khi chỉ mục yêu cầu thất bại. Kiểm tra định nghĩa thực tế nếu tên giống hoặc nếu tên khác nhưng cấu trúc tương đương. Chạy lại sau lỗi giữa chừng phải an toàn.
2. Tách DDL chỉ mục khỏi việc chuẩn hóa ID. [optimize_db.py](../../../backend/src/optimize_db.py:15) hiện cập nhật `employee_id` trên nhiều bảng, vì vậy dùng migration chỉ mục riêng cho đợt này. Ghi phiên bản migration, thời điểm chạy, chỉ mục thực sự được thêm và script gỡ riêng các chỉ mục mới nếu cần.
3. Kiểm thử từ DB mới, DB SQLite cũ chưa có index và DB đã có index cùng cấu trúc hoặc cùng tên. Chạy hai lần và kiểm tra lại danh mục. Đưa bước này vào runbook phát hành và bước tạo snapshot demo. Với SQL Server, chạy trên staging trước rồi lên lịch tạo từng chỉ mục lớn theo khả năng online và cửa sổ triển khai phù hợp.
4. Chỉnh thứ tự Raw Logs bằng `id` làm tiêu chí phụ cùng đợt và kiểm thử hai trang có nhiều bản ghi trùng thời điểm. Giữ giao diện phân trang hiện tại.
5. Đề xuất ngưỡng giữ chỉ mục là giảm từ 20% p95 hoặc 30% logical reads ở truy vấn mục tiêu, với p95 ghi hoặc đồng bộ tăng tối đa 10% trong cùng kịch bản tải. Kiểm tra cả các ca khác để phát hiện lựa chọn plan xấu hơn. Hiệu chỉnh ngưỡng sau khi có đường cơ sở. Nếu phải quay lui, dùng migration riêng để gỡ đúng index được ghi nhận đã tạo.

## 2. Lưu sẵn dữ liệu phục vụ danh sách Daily Summary

### 2.1 Thiết kế dữ liệu và đường đọc

- Thêm bảng đề xuất `DailySummaryFacts`, khóa `(work_date, employee_id)`. Lưu đầu vào tổng hợp hiện hành gồm lượt đầu/cuối, số Raw Log, giá trị máy đang dùng để lọc (`MAX(machine_ip)`), mã ca được gán và ca hiệu lực. Lưu theo kiểu SQL các trường lọc gồm giờ làm, phút đi muộn, phút về sớm, `matches_missing_filter`, cùng phiên bản phép tính. Định nghĩa `matches_missing_filter` đúng theo `tap_count < 2 or note` của API, gồm cả ngày vắng hoặc nghỉ có ghi chú. Kiểm chứng luôn cách xử lý `0`, `NULL` và các biên giờ theo điều kiện hiện tại.
- Giữ quy tắc trong [calculate_day](../../../backend/src/features/daily_summary/day_calculation.py:44). Worker dùng [build_daily_summary_query](../../../backend/src/features/daily_summary/report_query.py:212) và phép tính `output="web"`. Lưu trường cần lọc, rồi dùng [process_summary_rows](../../../backend/src/features/daily_summary/service.py:33) để dựng đầu ra và nạp lượt nghỉ trưa theo lô cho đúng trang. Join tên, mã đầy đủ, phòng ban và nguồn Employee từ bảng hiện hành. Khi thay đổi phòng ban có thể đổi ca mặc định hoặc quy tắc Xưởng 1一部, đánh dấu phần dữ liệu liên quan cần tính lại.
- Thêm bảng trạng thái theo `work_date`, có phiên bản nguồn, phiên bản đã tính, phiên bản phép tính, dấu mốc hoàn thành và thời điểm lỗi nếu có. Mỗi ngày có một dấu hoàn thành rõ ràng, kể cả ngày có 0 dòng. Mỗi yêu cầu đọc dữ liệu lưu sẵn khi có đủ ngày bắt đầu/kết thúc và toàn bộ ngày ở đúng phiên bản, ở trong phạm vi đã nạp. Nếu chưa đủ điều kiện, chạy luồng hiện tại cho toàn bộ yêu cầu để giữ tổng số dòng và thứ tự chính xác.
- Cờ cấu hình phân biệt tắt, chạy đối chiếu và bật đọc. Đợt đầu đọc từ bảng mới cho yêu cầu có đủ hai mốc ngày và bộ lọc đã đối chiếu, gồm bộ lọc theo giờ, thiếu lượt, đi muộn, về sớm, ca, máy, phòng ban và trạng thái. Khi có từ khóa Employee, dùng truy vấn cũ cho đến khi đối chiếu được hành vi tên/mã trên cả ba nguồn tạo dòng. Để mở rộng, lưu dấu nguồn của từng cặp ngày/Employee và tái dùng điều kiện tìm hiện có cho nhánh Raw Log, lịch ca và ngày tự sinh. Đường đọc mới lọc, đếm và phân trang trong SQL theo `work_date DESC, employee_id ASC`, kể cả trang ngoài phạm vi.
- Dùng giao dịch đọc nhất quán nếu môi trường hỗ trợ và đã cấu hình. Nếu đọc theo nhiều câu lệnh ở `READ COMMITTED`, so phiên bản ngày và phiên bản chung trước/sau toàn bộ đếm, lấy trang và nạp lượt trưa. Nếu thay đổi giữa chừng, bỏ kết quả và chuyển sang đường đọc hiện tại. Gói kết quả bao gồm tổng đếm, các dòng và phiên bản trước khi trả API.

### 2.2 Đánh dấu ngày cần tính lại ngay khi ghi nguồn

| Nguồn thay đổi | Phạm vi cần tính lại ở phiên bản đầu |
| --- | --- |
| Raw Log trực tiếp hoặc đồng bộ từ Attendance Machine | Với ngày lịch D, đánh dấu D và D−1. Bao phủ cả ngày từ timestamp và `attendance_date` khi khác nhau. Nếu có sửa/xóa, lấy cả giá trị cũ lẫn mới. Đánh dấu một lần cho mỗi ngày trong một lô đồng bộ. |
| Gán/sửa/xóa lịch ca từ Excel | Ngày lịch ca và hai ngày kề. Đối chiếu các ca có lượt trước 03:00, nhánh ca đêm trước 10:00 và lượt ngày kế tiếp. |
| Employee Local Registry, Employee Metadata, xác minh Employee, rời hoặc quay lại Attendance Machine | Mọi ngày trong phạm vi đã nạp khi thay đổi có thể làm đổi phòng ban dùng tính ca hoặc tư cách sinh dòng vắng. Có thể dùng phiên bản nguồn chung cho nhập Excel và thay đổi hàng loạt. Cập nhật chỉ tên/mã hiển thị đọc trực tiếp từ nguồn. Kiểm tra cả xóa và phục hồi hồ sơ. |
| Tạo/sửa/xóa Shift Definition hoặc phát hành đổi công thức | Tăng phiên bản nguồn chung, đưa toàn bộ phạm vi đang dùng về trạng thái cần tính lại. Ưu tiên tháng hiện tại và tháng trước. |

- Ghi dấu thay đổi cùng giao dịch ghi nguồn. Kiểm kê các writer trong [đồng bộ Raw Logs](../../../backend/src/features/logs/service.py:155), [live monitor](../../../backend/src/features/machines/live_monitor.py:249), [nhập Excel](../../../backend/src/features/daily_summary/service.py:142), [đối soát Employee](../../../backend/src/features/employees/registry_service.py:50), [xác minh nền](../../../backend/src/features/daily_summary/employee_verification.py:44), thao tác Employee trên Attendance Machine và [CRUD Shift Definition](../../../backend/src/features/shift_definitions/router.py:15). `sync_employees_full` có nhiều lần commit, nên đánh dấu ở từng lần có ghi ảnh hưởng. Giữ hành vi xác minh nền của API và đo chi phí riêng.
- Kiểm kê cả script vận hành và nguồn ghi trực tiếp ngoài ứng dụng. Trước khi bật đường đọc mới, các luồng này phải cập nhật trạng thái trong giao dịch, hoặc được chạy theo quy trình tắt đường đọc mới, ghi dữ liệu, tính lại và xác minh trước khi bật lại. Xác nhận tất cả tiến trình ghi đang chạy đã hỗ trợ cơ chế đánh dấu trước khi backfill.

### 2.3 Worker và nạp dữ liệu lịch sử

1. Đợt đầu làm lại theo ngày để tránh phải duy trì phạm vi Employee riêng cho từng sự kiện. Worker gộp các lần ghi liên tiếp, đọc dữ liệu theo lô ngày nhỏ, tận dụng truy vấn hiện tại có đệm ngày cho ca đêm. Thực hiện ngoài request. Giới hạn số lô đồng thời, ưu tiên lô gần nhất và đo thông lượng trước khi tăng kích thước lô.
2. Worker chụp phiên bản nguồn của ngày và phiên bản chung trước khi đọc. Khi công bố, khóa hoặc cập nhật có điều kiện trên trạng thái, kiểm tra lại cả hai phiên bản, thay tập dòng của ngày và ghi dấu hoàn thành trong một giao dịch. Nếu đầu vào đổi, hủy kết quả cũ và xếp lại ngày. Worker chết hoặc claim hết hạn có thể chạy lại. Không để một worker cũ ghi đè phiên bản mới.
3. Nạp tháng hiện tại đến hôm nay và tháng trước trước để bao phủ khoảng mặc định của UI. Mở rộng đến 90 ngày nếu phần lớn truy vấn vẫn nằm ngoài phạm vi. Dùng lệnh có `start_date`, `end_date`, kích thước lô, chế độ chạy thử, checkpoint sau commit và báo tiến độ. Ước lượng số dòng bằng số Employee Excel × số ngày cộng các cặp Raw Log/lịch ca ngoài tập đó. Kiểm tra tăng dung lượng, transaction log và ảnh hưởng tới đồng bộ khi chạy.
4. Theo dõi tỷ lệ đọc bảng mới, lý do quay về, p95 theo đường đọc, số ngày chờ và độ trễ từ lúc ghi nguồn đến khi ngày được tính lại. Nếu quẹt ca làm khoảng mặc định thường xuyên phải quay về, đo lại theo tải thật rồi chuyển các thay đổi Raw Log thường xuyên sang làm lại theo `(employee_id, work_date)`. Giữ dấu đã hoàn thành theo ngày và cấm công bố ngày còn khóa chờ. Ưu tiên bước này theo số liệu thay vì tăng worker ngay.

### 2.4 Đối chiếu, mở dần và quay lui

- Thêm đối chiếu JSON theo từng trường, thứ tự, tổng đếm và phân trang giữa hai đường trên cùng bộ dữ liệu. Ma trận gồm 1/7/31 ngày, trang đầu/sâu/vượt phạm vi, ngày không có dữ liệu, Employee Excel không có Raw Log, các bộ lọc riêng và kết hợp, ca ngày và ca qua nửa đêm, hai lượt trùng giờ, biên checkout +2 giờ, Xưởng 1一部, nghỉ phép, giờ nghỉ trưa, Employee rời/quay lại Attendance Machine và đổi Shift Definition. Chạy cả SQLite lẫn SQL Server staging.
- Kiểm thử vận hành gồm ghi Raw Log trong lúc worker tính và trong lúc API đếm/lấy trang, hai worker tranh cùng ngày, chạy lại sau khi worker chết, rollback giao dịch nguồn, import Excel lỗi sau commit giữa chừng, log bổ sung muộn và ngày đang chờ trở thành sẵn sàng. Đo tác vụ trên DB fixture hoặc bản sao. Chạy toàn bộ `uv run pytest backend/tests`. Dùng test Excel hiện có để kiểm tra dùng chung phép tính không phát sinh hồi quy.
- Trình tự phát hành là tạo bảng → phát hành writer và worker với đường đọc cũ → nạp dữ liệu và đối chiếu ở staging → bật đối chiếu có lấy mẫu → bật đọc theo môi trường hoặc instance → theo dõi trong ít nhất một kỳ đồng bộ và một ca qua đêm. Đường đọc mới có thể quay về bằng cờ cấu hình. Giữ bảng và cơ chế đánh dấu để kiểm tra và khôi phục nhanh. Nếu đã quay phiên bản ứng dụng về bản chưa có writer, tính lại phạm vi đã công bố trước lần bật tiếp theo.
- Điều kiện mở rộng đề xuất là 0 sai khác kết quả, p95 Daily Summary có bộ lọc tính toán giảm ít nhất 50% trên kỳ 31 ngày đại diện, p95 nhánh thông thường và ghi Raw Log tăng tối đa 10%, p95 thời gian cập nhật sau khi nguồn thay đổi tối đa 60 giây. Đo p95 đầu cuối tính cả lúc quay về truy vấn hiện tại. Mục tiêu ban đầu là ít nhất 90% yêu cầu cho khoảng mặc định và bộ lọc đã hỗ trợ dùng được bảng mới trong giờ có quẹt. Nếu chưa đạt, dùng lý do quay về và số liệu hàng chờ để ưu tiên tối ưu worker hoặc phạm vi nạp tiếp theo.

## Thứ tự bàn giao và ước lượng

| Đợt | Kết quả bàn giao | Ước lượng |
| --- | --- | --- |
| 1A | Đường cơ sở SQLite và SQL Server, danh mục chỉ mục, chọn ứng viên bằng execution plan | 0,5–1 ngày công |
| 1B | Migration chỉ mục, test chạy lặp, đo lại SQL và ghi dữ liệu, bàn giao runbook | 1–2 ngày công |
| 2A | Schema, API đọc sau cờ cấu hình, fixture đối chiếu hai đường | 2–3 ngày công |
| 2B | Gắn các luồng ghi, worker, lệnh backfill và thử lỗi/chạy đồng thời | 3–5 ngày công |
| 2C | Đối chiếu SQL Server staging, đo tải, bật dần và bàn giao rollback | 1–2 ngày công |

Ước lượng tính theo thời gian kỹ thuật, chưa gồm thời gian chờ môi trường SQL Server thử nghiệm, nạp dữ liệu thật hoặc cửa sổ phát hành. Đợt 1 có thể phát hành độc lập. Chốt ưu tiên và ngưỡng của đợt 2 sau số đo đợt 1.
