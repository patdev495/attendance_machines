# Tiến độ triển khai vòng đời xuất Daily Summary

Người dùng đã xác nhận cả S1 HTTP/workbook và S2 trình duyệt ngày 2026-12-18. Mốc bắt đầu `3e10a52`; chưa commit hoặc phát hành.

## Môi trường và baseline

- Cấu hình SQLite/static/audio/machines thử nghiệm trước khi import app. Không dùng `DEMO_MODE=true` để tránh ghi DB demo hiện có.
- Vô hiệu kết nối Attendance Machine trong fixture vòng đời ứng dụng; các test phần cứng hiện có vẫn tự cấp adapter giả của chúng.
- Thống nhất import model và kết nối đọc Shift Definition cũ với fixture DB.
- Baseline: `uv run pytest backend/tests -q` đạt **104 passed**.

## Bằng chứng Red → Green đã quan sát

| Hành vi | Red quan sát được | Kết quả sau implementation |
| --- | --- | --- |
| Giữ chỗ trước chạy nền | Yêu cầu thứ hai trả 200, kỳ vọng 409 | Đạt qua HTTP, dùng barrier ở ASGI send thay vì sleep |
| Trạng thái theo lần xuất | Response không có job_id | Đạt; A giữ kỳ của A sau khi B bắt đầu |
| Chế độ xuất không hợp lệ | `view_mode=unknown` trả 200, kỳ vọng 422 | Đạt; validation không chiếm slot |
| Tải một lần | Lần tải thứ hai trả 404, kỳ vọng 410 | Đạt; status kết thúc là consumed |
| Hủy trước worker | Phản hồi hủy không có state | Đạt; giữ cancelling đến khi worker dừng |
| Hết hạn tệp chưa tải | Sau khi tiến đồng hồ 1801 giây vẫn tải được 200 | Đạt; trả 410, state expired |
| Tệp biến mất | FileResponse ném RuntimeError từ FileNotFoundError | Đạt; trả 410 có mã lỗi |
| Lỗi đóng kết nối | OSError thoát khỏi background task sau khi đã công bố ready | Đạt; đóng tài nguyên trước khi công bố, failed và giải phóng slot |
| Tab gặp bận | Trình duyệt không hiển thị thông báo bận mong đợi | Đạt trên Chromium, backend thật |
| Reload khi đang chạy | Nút xuất được bật sau reload | Đạt; tiếp tục theo mã đã lưu và tải đúng kết quả |
| Download request chưa tới server | Sau reload chỉ hiện ready, không bàn giao tệp | Đạt; reload dựa trên trạng thái backend, chỉ lưu mã trong sessionStorage |
| Hủy sau truy vấn đầu | Tiếp tục dùng kết nối đã mất, kết thúc failed thay vì cancelled | Đạt; checkpoint giữa các query và khi chuẩn bị Raw Log |
| Hủy tác vụ đã xong | Phản hồi 409 thiếu state | Đạt; state được lấy dưới lock và đưa vào phản hồi |
| Tên tải theo kỳ | Tên chỉ chứa thời điểm tải hiện tại | Đạt; tên dùng ngày bắt đầu/kết thúc của đúng mã |
| Reload lần nữa sau mất tác vụ | Thông báo biến mất vì đã xóa mã khỏi sessionStorage | Đạt; giữ mã để giải thích tác vụ bị mất đến khi xuất lần mới |
| Mất response khởi chạy | Background không chạy, request sau luôn bị 409 | Đạt; response adapter bảo đảm bàn giao background trong finally có shield |

Các ca hồi quy bổ sung đạt ngay từ lần chạy đầu vì được bảo đảm bởi implementation vừa có: hủy lúc Workbook.save đang bị chặn, lỗi tạo kết nối DB, hai download tranh cùng kết quả, A/B giữ workbook riêng, thiếu/mã lạ bị từ chối, reload sau bàn giao không tải lại. Không báo các ca này là đã từng Red.

## Kiểm chứng

- S1 mới: **19 passed** ở lần chạy riêng gần nhất.
- S2 cuối: **8 passed** trên Chromium với backend thật sau các sửa cuối.
- Toàn bộ backend cuối: **123 passed**, gồm 19 test S1 mới; 3 cảnh báo deprecation đã có sẵn.
- Build frontend cuối đã đạt, bundle `index-BUc6HdU1.js`; build ở OS temp và sẽ sao chép đúng index/assets để giữ thư mục audio hiện có.
- Môi trường Chromium/Playwright đã cài và chạy được với server thử nghiệm riêng; lỗi readiness ban đầu của harness đã sửa bằng timeout riêng cho từng lần dò HTTP.

## Standards

Review độc lập phát hiện một lệch quy trình P3: một số test hồi quy được thêm sau khi implementation đã bảo đảm hành vi và đạt ngay, không từng Red. Giữ ghi nhận trung thực ở trên, không tuyên bố mọi test đều đã Red. Không phát hiện vi phạm AGENTS hoặc vấn đề code cần chặn; hai seam và adapter kiểm thử phù hợp phạm vi đã chốt.

## Spec

Review độc lập phát hiện bốn điểm: tệp ready bị kẹt sau request tải mất trước server, thiếu checkpoint giữa query, thiếu state ở cancel 409 và tên tải không phản ánh kỳ. Cả bốn đã có test Red trước sửa và Green sau sửa. Reviewer đã rà lại và xác nhận khắc phục; hai delta lost-response/reload lặp cũng không còn finding đáng chặn qua rà tĩnh.

## Production

Người dùng đã yêu cầu tiếp tục rồi deploy production. Đã xác minh qua SSH: `192.168.209.62`, checkout `D:\projects_production\NY_attendance_sys_new`, service `ny-attendance-8005`, HEAD ban đầu `3e10a52`, tracked tree sạch, chỉ có cấu hình máy untracked. Service chạy một process ứng dụng qua `uv run python backend/src/main.py --host 0.0.0.0 --port 8005`.

Quy trình phát hành: sao lưu cấu hình và commit cũ ngoài checkout, xác minh đúng release SHA, fast-forward, restart service, đối chiếu bundle/OpenAPI rồi smoke export một ngày tương lai qua MSSQL thật. Smoke không thay đổi Employee hoặc giao thức/cấu hình Attendance Machine. Nhật ký thực thi và rollback nằm trong `D:\projects_production\attendance-deploy-backups\<timestamp>-<release>\release.json`; kết quả thực tế được báo sau khi triển khai.

Chưa chạy ma trận số liệu một kỳ chấm công thực tế trên MSSQL staging. Các phép tính không thay đổi trong phạm vi này; baseline và test đầu ra tiếp tục bảo vệ hành vi trên SQLite.
