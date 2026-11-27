# Firebase Mirror

Bản mirror các gói Firebase cho Unity mà Google phát hành, để registry [RiseOn UPM](https://github.com/riseongamestudio/upm) phục vụ.

- Gồm 13 gói: app, analytics, app-check, auth, crashlytics, database, firebaseai, firestore, functions, installations, messaging, remote-config, storage. Lấy mọi version từ 13.17.0 trở đi.
- Mỗi version Firebase là một Release mang tên version đó, ví dụ `14.2.0`. Release chứa một file `<tên gói>-<version>.tgz` cho mỗi gói, giữ nguyên từng byte tarball UPM của Google.
- Workflow `Mirror` chạy mỗi ngày. Muốn có ngay bản Google vừa ra thì chạy tay bằng Actions > Mirror > Run workflow. Registry nhận bản mới ở lượt chạy kế tiếp của nó, tối đa 5 phút sau.
- File đã lên Release thì không bao giờ bị tải lên lại.

Dùng các gói này qua registry; cách khai trong project xem README của repo `upm`.