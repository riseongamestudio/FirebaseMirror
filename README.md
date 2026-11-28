# Firebase Mirror

Bản mirror các gói Firebase cho Unity mà Google phát hành, để registry [RiseOn UPM](https://github.com/riseongamestudio/upm) phục vụ.

- Gồm 13 gói: app, analytics, app-check, auth, crashlytics, database, firebaseai, firestore, functions, installations, messaging, remote-config, storage. Lấy mọi version Firebase mà Google còn cho tải tarball UPM, theo danh sách version trong release notes Firebase cho Unity và Release trên GitHub của firebase-unity-sdk. Version hay gói nào Google không còn tarball thì bỏ qua.
- Mỗi version Firebase là một Release mang tên version đó, ví dụ `14.2.0`. Release chứa một file `<tên gói>-<version>.tgz` cho mỗi gói, giữ nguyên từng byte tarball UPM của Google.
- Workflow `Mirror` chạy mỗi ngày. Muốn có ngay bản Google vừa ra thì chạy tay bằng Actions > Mirror > Run workflow. Chạy xong, workflow gọi `Index` của repo upm, nên registry có bản mới sau khoảng một phút.
- File đã lên Release thì không bao giờ bị tải lên lại.

## Dùng trong project

Thêm hai registry vào `Packages/manifest.json`, rồi khai gói theo version như gói Unity thường. Mục OpenUPM là cho `com.google.external-dependency-manager`, gói mà `com.google.firebase.app` phụ thuộc. Unity chọn registry theo scope khớp dài nhất, nên `com.google.firebase` vẫn lấy từ RiseOn dù OpenUPM khai `com.google`.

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

```json
"com.google.firebase.analytics": "13.17.0",
"com.google.firebase.remote-config": "13.17.0"
```

Các gói Firebase trong một project phải cùng version. Project đã có hai registry này (ví dụ vì đã dùng pack RiseOn) thì chỉ cần khai gói.
