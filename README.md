# Firebase Mirror

Repo này mirror tarball UPM Firebase Unity của Google để [RiseOn UPM](https://github.com/riseongamestudio/upm) lập chỉ mục. Người dùng Unity nhận nguyên bytes của Google; mirror không sửa source, manifest, license hay notice trong archive.

## Người dùng Unity

Người dùng chọn một version Firebase cho toàn bộ module trong project. Mirror liệt kê hợp của mọi version ổn định trong [release notes Unity](https://firebase.google.com/support/release-notes/unity) và GitHub Releases của [Firebase Unity SDK](https://github.com/firebase/firebase-unity-sdk/releases); không giới hạn ở latest hay một version tối thiểu. Mỗi version có một Release và asset `<tên gói>-<version>.tgz` cho từng module còn tarball. HTTP 404 của một module không loại các module còn lại.

Adapter thử 15 module trong `mirror.MODULES` trên toàn bộ version: app, analytics, app-check, auth, crashlytics, database, dynamic-links, firebaseai, firestore, functions, installations, instance-id, messaging, remote-config và storage. Người bảo trì giữ cả module UPM lịch sử như Dynamic Links và Instance ID trong inventory, kể cả khi SDK mới đã gỡ module; người thêm module đối chiếu cả release notes và script đóng gói của các bản SDK cũ. Đây là danh sách ứng viên, không phải cam kết mọi module có ở mọi version. Mirror không suy ra một module cũ đã ngừng dịch vụ vẫn dùng được từ việc tarball còn tải được.

Người chọn phiên bản dùng yêu cầu Unity của đúng family, đối chiếu [release notes](https://firebase.google.com/support/release-notes/unity) trước khi nâng:

| Firebase family | Unity tối thiểu Google công bố |
|---|---|
| 14.x | Unity 2022 LTS (2022.3), từ 14.0.0 |
| 13.x | Unity 2021, từ 13.0.0 |
| 12.x | Unity 2020, từ 12.0.0 |
| Cũ hơn | Đọc yêu cầu của đúng bản trong release notes |

Người build Apple/Android còn phải kiểm yêu cầu SDK, Xcode, deployment target và API của đúng bản. Mirror không chứng nhận khả năng chạy của Firebase trên thiết bị.

Người cấu hình project thêm hai registry sau vào `Packages/manifest.json`, rồi khai dependencies theo version. OpenUPM cung cấp EDM4U và các dependency liên quan; scope dài hơn `com.google.firebase` giữ Firebase ở RiseOn.

```json
"scopedRegistries": [
  {
    "name": "RiseOn",
    "url": "https://upm.riseongamestudio.com",
    "scopes": [ "com.riseon", "com.google.firebase", "appsflyer-unity-plugin" ]
  },
  {
    "name": "OpenUPM",
    "url": "https://package.openupm.com",
    "scopes": [ "com.cysharp", "com.annulusgames", "com.google" ]
  }
]
```

Người dùng thêm ví dụ sau vào object `dependencies`; project đã khai registry chỉ cần thêm các package:

```json
"com.google.firebase.analytics": "13.17.0",
"com.google.firebase.remote-config": "13.17.0"
```

## Người vận hành mirror

Workflow `Mirror` chạy hằng ngày hoặc qua Actions > Mirror > Run workflow, có giới hạn 60 phút và serialize các lượt chạy. Repo maintainer cấp `contents: write` qua `github.token` cho việc tạo Release/upload trong repo này. Producer khám phá toàn inventory trước khi ghi, đọc `sources.json` trên nhánh main công khai của consumer UPM và yêu cầu đủ 15 module thuộc đúng owner FirebaseMirror. Registry maintainer đưa mapping đã duyệt lên consumer trước khi cho phép producer publish; mapping local chưa đủ để qua preflight. Producer kiểm archive bằng validator UPM đã pin và chỉ upload asset thiếu. Producer tải lại asset sau upload để kiểm trạng thái uploaded, size, identity và SHA-256; tên trùng không đủ để tính thành công.

Người kiểm dùng Python 3.11 và gh CLI. Người chuẩn bị tooling chạy các lệnh sau; bootstrap chỉ tải bundle chuẩn tại SHA trong `tooling-pin.json` rồi xác minh digest, không ghi GitHub:

```text
python bootstrap.py
python mirror.py --verify-tooling
python -m pip install -r .riseon-tooling/tools/riseon/requirements.txt
```

Người có bundle local đúng pin dùng `python bootstrap.py --source <UPM-hoặc-bundle-local>` để chuẩn bị offline. Bundle đã tồn tại nhưng sai bytes làm lệnh lỗi; người đổi pin chuẩn bị và kiểm bundle sạch riêng.

Người kiểm asset hiện hữu đặt `GITHUB_REPOSITORY=riseongamestudio/FirebaseMirror`, xác thực gh bằng quyền đọc phù hợp rồi chạy `python mirror.py --doctor`. Doctor đọc inventory và asset, tải lại bytes để validate, không tạo/upload/xóa asset và không tải tarball Google cho asset thiếu. Người kiểm archive mới chạy `python mirror.py --dry-run`; lệnh này tải và validate nguồn thiếu, không ghi GitHub. Người được phép publish chạy `python mirror.py` sau khi kiểm receipt và hoàn tất bàn giao mapping consumer. Preflight cũng áp dụng cho doctor/dry-run; thiếu hoặc trùng owner làm lệnh lỗi trước mọi upload.

Người vận hành dùng chung inventory đầy đủ cho publish, doctor và dry-run; parser kiểm host/path/fragment, version stable và nhãn archive khớp nhau. Trang nguồn thiếu heading hoặc inventory archive, link sai schema hoặc GitHub Releases đổi schema làm discovery lỗi trước khi xử lý asset. Người xử lý lỗi kiểm lại nguồn chính thức; số version phụ thuộc nguồn tại thời điểm chạy.

Người vận hành đọc `mirror-receipt.json` và `mirror-summary.md`: discovered/existing/mirrored/404/rejected/failed, provenance URL/ref, terms, manifest license, digest archive và license/notice files. Dry-run có thêm validated. Producer ghi receipt sau từng package; archive lỗi giữ lượt chạy đỏ nhưng vẫn xử lý package tốt. Người vận hành xem `unprocessed` để biết số ứng viên chưa xử lý khi lượt chạy dừng.

Người chạy lại giữ `mirror-verified.json` hoặc chọn `--checkpoint <đường dẫn>`; producer ghi file này sau mỗi lần xác minh bytes thành công. Workflow restore checkpoint và save cả khi producer lỗi. Checkpoint gắn với repository, fingerprint validator, provenance, release ID và metadata asset. Producer chỉ bỏ tải lại asset khi GitHub còn báo cùng ID, trạng thái uploaded, size, URL, thời điểm cập nhật và SHA-256 đã kiểm; asset thiếu digest vẫn được tải và đối chiếu bytes. Doctor luôn tải lại bytes. Người xử lý `E_IMMUTABLE` giữ checkpoint và nhờ maintainer điều tra asset đã đổi hoặc mất; checkpoint sai schema hoặc sai repository/tooling báo `E_CHECKPOINT`, cần kiểm lại bằng file checkpoint riêng.

Người vận hành giữ toàn lịch sử module/version; producer lấy danh sách Release phân trang một lần trong lượt chạy, lấy assets một lần cho mỗi Release đã gặp và cập nhật cache sau create/upload. Khi GitHub báo hết quota hoặc secondary rate limit, producer dừng gọi tiếp, ghi reset/retry-after khi API cung cấp và trả exit 1. Người chạy lại chờ mốc đó rồi dùng cùng checkpoint để tiếp tục phần còn thiếu. Parser rỗng/sai schema, lỗi quyền hoặc lỗi mạng không thành “không có bản mới”. Nếu mọi ứng viên đều trả 404 và không có asset hợp lệ, producer báo `E_SOURCE_UNAVAILABLE`, exit 1 và không tạo Release rỗng.

Người xử lý lỗi phân biệt các tình trạng sau:

| Tình trạng | Việc người vận hành làm |
|---|---|
| HTTP 404 tarball Google | Xem module/version ghi trong receipt; các module khác vẫn được xử lý |
| 401/403 | Kiểm quyền; không coi là thiếu Release/tarball |
| `E_GH_RATE_LIMIT`, GitHub 429 hoặc 403 có rate headers | Xem reset/retry-after trong receipt/summary, chờ rồi chạy lại với cùng checkpoint; lượt hiện tại dừng ở lỗi rate đầu tiên |
| 5xx/transport; 429 từ nguồn Google | Xem status, stderr và headers; GET retry tối đa 3 lần với khoảng chờ tối đa 10 giây; chạy lại sau khi xử lý nguyên nhân |
| `E_OWNERSHIP` | Registry maintainer đối chiếu đủ 15 module và owner duy nhất trong consumer main; producer giữ toàn inventory lịch sử |
| `ASSET_PENDING`, starter hoặc size 0 | Ghi đúng asset ID và nhờ maintainer kiểm trạng thái đã served trước remediation; producer không xóa hoặc clobber |
| Archive/identity/digest/budget lỗi | Xem diagnostic; không upload bytes bị từ chối |
| Upload mất response | Producer đối chiếu asset quan sát được và bytes; chưa xác minh được thì giữ lỗi, chạy lại để resume phần thiếu |

Repo maintainer giữ asset đã phục vụ bất biến. Người vận hành dùng [runbook UPM tại revision đã duyệt](https://github.com/riseongamestudio/upm/blob/e5542e61a264342e4cca91761aa0f976b6de8728/docs/troubleshooting.md) để phối hợp registry maintainer và chạy doctor UPM theo runbook để tải dist, đối chiếu checksum đã served. Người vận hành không dùng trạng thái Index `COMPLETE` để xác nhận dist cũ còn nguyên vẹn: Index bỏ qua version đã served. Repo maintainer chỉ thay starter khi được cho phép riêng theo đúng ID. Mirror không có đường tự sửa asset cũ.

Người vận hành xem `archiveBudget` trong receipt: producer và Index dùng chung giới hạn archive từ tooling đã pin (384 MiB compressed, 1 GiB mỗi file, 1.280 MiB tar giải nén, 20.000 member). Nguồn số Firebase app 6.16.0 và biên dự phòng nằm trong config UPM. Producer không ghi đè budget source/JSON của validator.
