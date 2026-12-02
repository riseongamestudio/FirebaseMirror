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

Workflow `Mirror` chạy hằng ngày hoặc qua Actions > Mirror > Run workflow, có giới hạn 60 phút và serialize các lượt chạy. Repo maintainer cấp `contents: write` qua `github.token` cho việc tạo Release/upload trong repo này. Producer khám phá toàn inventory trước khi ghi, kiểm archive bằng validator UPM đã pin và chỉ upload asset thiếu. Producer tải lại asset sau upload để kiểm trạng thái uploaded, size, identity và SHA-256; tên trùng không đủ để tính thành công.

Người kiểm dùng Python 3.11 và gh CLI. Người chuẩn bị tooling chạy các lệnh sau; bootstrap chỉ tải bundle chuẩn tại SHA trong `tooling-pin.json` rồi xác minh digest, không ghi GitHub:

```text
python bootstrap.py
python mirror.py --verify-tooling
python -m pip install -r .riseon-tooling/tools/riseon/requirements.txt
```

Người có bundle local đúng pin dùng `python bootstrap.py --source <UPM-hoặc-bundle-local>` để chuẩn bị offline. Bundle đã tồn tại nhưng sai bytes làm lệnh lỗi; người đổi pin chuẩn bị và kiểm bundle sạch riêng.

Người kiểm asset hiện hữu đặt `GITHUB_REPOSITORY=riseongamestudio/FirebaseMirror`, xác thực gh bằng quyền đọc phù hợp rồi chạy `python mirror.py --doctor`. Doctor đọc inventory và asset, tải lại bytes để validate, không tạo/upload/xóa asset và không tải tarball Google cho asset thiếu. Người kiểm archive mới chạy `python mirror.py --dry-run`; lệnh này tải và validate nguồn thiếu, không ghi GitHub. Người được phép publish chạy `python mirror.py` sau khi kiểm receipt.

Người vận hành đọc `mirror-receipt.json` và `mirror-summary.md`: discovered/existing/mirrored/404/rejected/failed, provenance URL/ref, terms, manifest license, digest archive và license/notice files. Dry-run có thêm validated. Producer checkpoint sau từng package; archive lỗi giữ lượt chạy đỏ nhưng vẫn xử lý package tốt. Parser rỗng/sai schema, lỗi quyền hoặc lỗi mạng không thành “không có bản mới”. Nếu mọi ứng viên đều trả 404 và không có asset hợp lệ, producer báo `E_SOURCE_UNAVAILABLE`, exit 1 và không tạo Release rỗng.

Người xử lý lỗi phân biệt các tình trạng sau:

| Tình trạng | Việc người vận hành làm |
|---|---|
| HTTP 404 tarball Google | Xem module/version ghi trong receipt; các module khác vẫn được xử lý |
| 401/403 | Kiểm quyền; không coi là thiếu Release/tarball |
| 429/5xx/transport | Xem status, stderr và rate headers; GET retry tối đa 3 lần với khoảng chờ tối đa 10 giây; chạy lại sau khi xử lý nguyên nhân |
| `ASSET_PENDING`, starter hoặc size 0 | Ghi đúng asset ID và nhờ maintainer kiểm trạng thái đã served trước remediation; producer không xóa hoặc clobber |
| Archive/identity/digest/budget lỗi | Xem diagnostic; không upload bytes bị từ chối |
| Upload mất response | Producer đối chiếu asset quan sát được và bytes; chưa xác minh được thì giữ lỗi, chạy lại để resume phần thiếu |

Repo maintainer giữ asset đã phục vụ bất biến. Người vận hành dùng [runbook UPM tại revision đã pin](https://github.com/riseongamestudio/upm/blob/5afd0cf00bbfd6c1ec6ceb7006bcffb82373b5a4/docs/troubleshooting.md) để phối hợp registry maintainer; thay starter cần cho phép riêng theo đúng ID. Mirror không có đường tự sửa asset cũ.

Người vận hành xem `archiveBudget` trong receipt: profile Firebase cho phép tối đa 256 MiB compressed, 256 MiB mỗi file, 1 GiB sau giải nén và 20.000 member. Profile này áp trước khi gọi validator chung vì SDK có binary native lớn; các giới hạn path/type/identity/dependency vẫn được kiểm. Registry maintainer đối chiếu budget consumer Index trước khi triển khai; profile producer không tự đổi cấu hình consumer.

## Registry maintainer và org admin

Workflow yêu cầu chạy `Index` của repo upm khi có upload đã xác minh và có secret tổ chức `UPM_INDEX_TOKEN`. Org admin quản secret có quyền Actions ghi trên upm; token này dùng riêng cho dispatch, quyền publish asset trong FirebaseMirror đến từ `github.token`.

Người vận hành đọc `indexRequest` trong receipt: `INDEX_REQUESTED` chỉ xác nhận gửi yêu cầu, `INDEX_NOT_REQUESTED` là chưa gửi, `INDEX_REQUEST_FAILED` là dispatch lỗi. Thiếu token hoặc dispatch lỗi tạo cảnh báo và giữ summary đúng trạng thái. Khi producer partial nhưng có upload tốt, workflow vẫn có thể yêu cầu Index; trạng thái producer vẫn đỏ.

Registry maintainer chạy Index thủ công hoặc chờ lịch nếu thiếu token, dispatch lỗi hay Release được tạo ngoài workflow. Người dùng chỉ coi đã phục vụ khi Index/Pages và client resolve được xác minh; thời gian sau Mirror không phải SLA. Repo maintainer kiểm lịch trong Actions; workflow đang tắt không tự chạy để bật lại chính nó.

## Người đóng góp

Người sửa đọc [CONTRIBUTING](CONTRIBUTING.md), thêm fixture cho parser/module mới và chạy kiểm offline:

```text
python -B -m unittest discover -s tests -v
python -B examples/fixture_adapter.py
```

Fixture chỉ dùng bộ nhớ và dữ liệu giả, không gọi tài khoản hay mạng. CI `Check mirror contract` chạy suite/fixture trên Windows và Linux, kiểm digest cùng pin trước cài dependency. Người đổi API/tooling ghi hướng nâng cấp trong [CHANGELOG](CHANGELOG.md).
