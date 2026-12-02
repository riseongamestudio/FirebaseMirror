# Changelog

## [Unreleased]

### Thay đổi

- Người vận hành backfill cả module UPM lịch sử Dynamic Links và Instance ID trên toàn bộ version; tarball còn nguồn được validate và giữ nguyên bytes, HTTP 404 của từng module/version vẫn được ghi riêng. Người đóng góp kiểm inventory bằng danh sách kỳ vọng độc lập và fixture có manifest/dependency cho các module lịch sử.
- Người vận hành dùng producer contract G05 để kiểm archive/name/version/path/dependencies/budget và provenance trước upload, tải lại asset để xác minh trạng thái/size/SHA-256; asset hiện hữu không bị clobber.
- Người xử lý lỗi nhận status, stderr, rate headers và retry GET hữu hạn; chỉ HTTP 404 đã xác nhận mới là nguồn thiếu hoặc Release chưa tồn tại.
- Người vận hành nhận receipt/summary checkpoint và partial exit 1; module tốt vẫn hoàn tất khi module khác lỗi. Nguồn sai schema hoặc toàn 404 không báo lượt chạy thành công.
- Registry maintainer nhận trạng thái yêu cầu Index có điều kiện theo token; thiếu token/dispatch lỗi có cảnh báo. Người dùng có hướng dẫn family Firebase/Unity và không còn lời hứa thời gian lập chỉ mục.
- Người đóng góp kiểm pin/bootstrap, suite và fixture offline trên Windows/Linux; workflow giữ diagnostics khi producer thất bại.

- Người vận hành dùng budget Firebase 256 MiB compressed/file, 1 GiB tổng giải nén và 20.000 member; receipt ghi profile thực dùng. Binary native của Firebase app 13.17.0 vượt giới hạn 32 MiB/file mặc định của tooling RiseOn.

### Nâng cấp

Người gọi Python chuyển `versions()` không tham số và `fetch/gh` cũ sang adapter `mirror.packages(http, github)` cùng Package/Provenance/ReadResult; callback trả ReadResult, data=None chỉ đi kèm HTTP 404. Các hàm API cũ được bỏ, không có shim.

Người vận hành chuẩn bị tooling bằng bootstrap.py, xác minh pin trước cài requirements và dùng doctor/dry-run để xem receipt trước publish. Người gọi CLI thêm --receipt/--summary khi muốn đổi đường dẫn output. Repo này không có package.json để tăng version; tarball Firebase giữ version và bytes của Google.
