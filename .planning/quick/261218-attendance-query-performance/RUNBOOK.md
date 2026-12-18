# Chạy thử, phát hành và quay lui

Tham chiếu [kế hoạch](PLAN.md). Trước khi chuyển traffic sang Daily Summary lưu sẵn, chạy toàn bộ kiểm thử backend và kiểm tra SQL Server staging cùng phiên bản/edition với môi trường chạy thật. Kết nối cấu hình hiện tại báo SQL Server `10.50.1600.1`. Kiểm kê chỉ đọc nhận diện chỉ mục ngày Raw Log và chỉ mục phục vụ đồng bộ máy/ngày. Ba ứng viên chưa khớp định nghĩa là `idx_logs_time_id`, `idx_logs_employee_time` và `idx_daily_shifts_date_employee`. Kiểm tra kế hoạch truy vấn vì khóa cụm của SQL Server có thể đã cung cấp thứ tự phù hợp cho một số truy vấn.

## Chỉ mục

```powershell
uv run python backend/scripts/apply_indexes.py check
uv run python backend/scripts/apply_indexes.py check --sqlite 'C:\temp\attendance-copy.db'
uv run python backend/scripts/apply_indexes.py apply --sqlite 'C:\temp\attendance-copy.db'
```

`check` đối chiếu dạng khóa có thể dùng, kể cả chỉ mục tương đương dưới tên khác. Mã thoát `1` báo ứng viên thiếu, xung đột định nghĩa hoặc lỗi đọc. Tập ứng viên là một danh mục để đo và chọn. Dùng `--only` để xác nhận hoặc tạo từng chỉ mục đã chọn trên staging và tại cửa sổ phát hành.

```powershell
uv run python backend/scripts/apply_indexes.py apply --only idx_logs_time_id
uv run python backend/scripts/apply_indexes.py check --only idx_logs_time_id
```

CLI yêu cầu cả schema đích lẫn bảng đã tồn tại. Có thể thêm `--online` cho lệnh MSSQL `apply` khi edition và loại index hỗ trợ. `apply` MSSQL giới hạn chờ khóa 5 giây. Lưu stdout của `apply` và đối chiếu theo khóa index, execution plan, logical reads và p95 trước/sau. Bao gồm cả thời gian fallback Daily Summary và ghi Raw Log khi chạy đồng thời. Trên snapshot SQLite demo mới, chạy lệnh `apply --sqlite <đường-dẫn-snapshot>` sau bước tạo snapshot và trước khi đưa tệp vào bản đóng gói.

Kiểm tra cục bộ trên bản sao SQLite trong bộ nhớ, kỳ tháng 8 với 32.443 Raw Log trong cơ sở dữ liệu. Trung vị 10 lượt đo bộ lọc đi muộn là 122,78 ms ở nhánh cũ, 151,65 ms khi thêm mọi ứng viên và chạy `ANALYZE`, 13,15 ms ở nhánh đọc lưu sẵn. Hai nhánh trả cùng kết quả. Vì gói chỉ mục thử nghiệm làm một truy vấn dự phòng chậm hơn, cần đo và chọn từng ứng viên trên SQL Server staging trước khi áp dụng.

Khi quay lui, chỉ gỡ chỉ mục được ghi `created` trong đúng lần phát hành. Ví dụ nếu đã tạo `idx_logs_time_id` trên staging dùng schema `dbo`, SQL Server chạy `DROP INDEX [idx_logs_time_id] ON [dbo].[AttendanceLogs]`. Trên SQLite chạy `DROP INDEX "idx_logs_time_id"`. Chỉ mục hiện hữu có dòng `ready` được giữ lại.

## Daily Summary

| `DAILY_SUMMARY_MODE` | Hành vi |
| --- | --- |
| `off` (mặc định) | Truy vấn hiện tại. Worker và theo dõi thay đổi nguồn đều tắt. |
| `track` | Truy vấn hiện tại và ghi dấu thay đổi nguồn trong cùng giao dịch. Dùng để chuẩn bị hoặc quay lui nhanh trước khi bật lại. |
| `shadow` | Truy vấn hiện tại, bật worker, lấy mẫu đối chiếu với dữ liệu lưu sẵn. `DAILY_SUMMARY_SHADOW_SAMPLE` mặc định là `0.05`. |
| `on` | Bật worker và đọc dữ liệu lưu sẵn khi mọi ngày sẵn sàng. Yêu cầu có từ khóa hoặc phạm vi đang tính lại dùng truy vấn hiện tại. |

Đặt cấu hình qua môi trường chạy hoặc `backend/.env` rồi khởi động lại tiến trình chịu ảnh hưởng.

1. Phát hành ứng dụng ở `track` trên mọi tiến trình ghi. Khi khởi động, `init_db()` tạo `DailySummaryCoverage` và `DailySummaryFacts` nếu bảng chưa tồn tại. Xác nhận tiến trình vẫn chạy phiên bản cũ đã dừng trước khi nạp dữ liệu lịch sử. Kiểm tra lần ghi Raw Log và lần sửa ca trên staging.
2. Nạp tháng hiện tại đến hôm nay và tháng trước bằng CLI, hoặc chạy `shadow` để worker tự lên lịch. Với các kỳ cũ, CLI dùng khoảng ngày đóng tối đa 366 ngày mỗi lần. `--dry-run` chỉ in phạm vi. Một ngày đã hoàn tất đúng phiên bản sẽ được bỏ qua. Lệnh có thể chạy lại sau khi dừng giữa chừng. `changed` nghĩa là nguồn đổi trong lúc tính và ngày đó cần thử lại.

   ```powershell
   uv run python backend/scripts/backfill_daily_summary.py 2026-11-01 2026-12-18 --dry-run
   uv run python backend/scripts/backfill_daily_summary.py 2026-11-01 2026-12-18
   uv run python backend/scripts/backfill_daily_summary.py 2026-08-01 2026-08-31 --sqlite 'C:\temp\attendance-copy.db'
   ```

3. Ở `shadow`, xem log `Daily Summary comparison` và header `X-Daily-Summary-Comparison` trên yêu cầu được lấy mẫu. `X-Daily-Summary-Source` là `live` hoặc `stored`. So sánh kết quả bảng, tổng dòng, thứ tự, thời gian p95 và mức ảnh hưởng đến truy vấn thông thường khi chỉ mục đã có. Đối chiếu ít nhất một kỳ đại diện, một vòng đồng bộ và một ca qua đêm. Khi qua các ngưỡng trong kế hoạch, bật `on` từng môi trường hay từng tiến trình đọc.
4. Nếu cần quay lui khỏi `on`, chuyển về `shadow` với mẫu `0` để giữ worker hoặc dùng `track` để tạm dừng worker. Nếu đã chạy `off`, chạy phiên bản app cũ, dùng SQL trực tiếp hoặc dùng script ghi ngoài ứng dụng, chuyển toàn bộ writer về `track` và chạy `backfill_daily_summary.py <start> <end> --force` trên mọi kỳ đã có dữ liệu lưu sẵn trước khi bật đọc lại. Với nguồn ghi ngoài quy trình này đang chạy thường xuyên, tiếp tục dùng đường đọc hiện tại.

Worker mặc định chờ 5 giây giữa các lượt xử lý tối đa 7 ngày và ưu tiên ngày gần nhất. `DAILY_SUMMARY_POLL_SECONDS` điều chỉnh khoảng chờ. Log `Daily Summary published` ghi `age_ms` tính từ lần thay đổi gần nhất của ngày cho đến lúc công bố, còn `Daily Summary refresh` ghi thời gian xử lý và trạng thái. Khi nâng phiên bản làm thay đổi phép tính hoặc cách nhóm lượt, tăng `CALCULATION_VERSION` để hệ thống đánh dấu kết quả phiên bản trước không đủ điều kiện đọc. Thử ngưỡng p95 ghi và độ sẵn sàng tháng hiện tại dưới tải trước khi tăng nhịp worker.
