# Đóng góp cho Firebase Mirror

Người sửa và reviewer đọc [CONTRIBUTING chuẩn](https://github.com/riseongamestudio/upm/blob/5afd0cf00bbfd6c1ec6ceb7006bcffb82373b5a4/CONTRIBUTING.md) và [standards](https://github.com/riseongamestudio/upm/tree/5afd0cf00bbfd6c1ec6ceb7006bcffb82373b5a4/docs/standards) tại SHA trong tooling-pin.json trước khi sửa.

Người sửa adapter cập nhật `mirror.py`, liệt kê toàn version ổn định và module trong MODULES, giữ bytes vendor. Người thêm module đối chiếu release notes và script đóng gói của cả SDK cũ lẫn mới, giữ module UPM lịch sử trong inventory dù SDK mới đã gỡ. Người kiểm dùng danh sách kỳ vọng độc lập với MODULES để kiểm fanout qua cả version cũ và mới, explicit 404, schema đổi và trường hợp toàn 404. Người sửa nguồn không biến lỗi auth/rate/5xx thành not-found; provenance ghi URL, version ref và terms, không bịa commit SHA cho tarball Google.

Người sửa producer giữ contract G05 Package/Provenance/ReadResult, validator và SemVer tại pin UPM. Người kiểm dùng [các lệnh offline trong README](README.md#người-đóng-góp); fixture phải chứng minh no-write khi doctor/dry-run/validation lỗi, bytes và license giữ nguyên, partial có exit 1, resume không clobber và starter không bị tính là xong.

Người đổi tooling cập nhật SHA và SHA-256 toàn bộ file trong tooling-pin.json, xác minh trước import hoặc pip install, kiểm bundle sạch ở bản chép thử. Workflow và Python cùng đọc pin này. Người sửa Python/JSON/YAML/Markdown giữ LF theo .gitattributes; quy tắc BOM/CRLF của C# RiseOn không áp lên tarball hãng.

Reviewer dùng [PR checklist](.github/pull_request_template.md), kiểm README đúng hành vi hiện tại và CHANGELOG [Unreleased] có cách nâng cấp API. Repo maintainer giữ asset đã served bất biến; registry maintainer quản Index/Pages; org admin quản secret. Người thực thi kiểm offline trước; push/tag/release/dispatch hay thay asset thật cần lệnh vận hành được cho phép riêng.
