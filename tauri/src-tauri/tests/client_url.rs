//! `BackendUrl` 写入入口的判据（#525）。
//!
//! 放在独立的集成测试文件里：只经公开 API 断言，不掺进业务源文件。
//! 钉的是「外部能接触到的写入路径」——把 `set_from_listen_url` / `from_listen_host`
//! 内部的归一去掉，这里必红；想绕开这两个入口直接写槽位，业务代码根本编译不过
//! （字段私有，且 `BackendUrl` 定义在独立模块内）。

use togospace_lib::BackendUrl;

/// #525 主判据：槽位**唯一的写入入口**必须做归一。
#[test]
fn set_from_listen_url_normalizes_wildcard() {
    let slot = BackendUrl::from_listen_host("127.0.0.1", 8180);

    let written = slot.set_from_listen_url("http://0.0.0.0:18324");
    assert_eq!(written, "http://127.0.0.1:18324", "返回给日志的值应是归一后的地址");
    assert_eq!(slot.get(), "http://127.0.0.1:18324", "槽位里不能留通配地址");

    // READY 行后面可能跟路径：带尾斜杠同样要归一（#524 复验报告指出曾丢过这一例）。
    assert_eq!(slot.set_from_listen_url("http://0.0.0.0:18324/"), "http://127.0.0.1:18324");

    assert_eq!(slot.set_from_listen_url("http://[::]:9000"), "http://127.0.0.1:9000");
    assert_eq!(slot.get(), "http://127.0.0.1:9000");
}

/// 构造入口（启动时的初始值）同样必须归一——它是 READY 到达之前前端会读到的值。
#[test]
fn from_listen_host_normalizes_wildcard() {
    assert_eq!(
        BackendUrl::from_listen_host("0.0.0.0", 8180).get(),
        "http://127.0.0.1:8180"
    );
    assert_eq!(
        BackendUrl::from_listen_host("::", 8180).get(),
        "http://127.0.0.1:8180"
    );
}

/// 具体地址（局域网/手机访问靠它）不能被改写：归一不是「一律改回回环」。
#[test]
fn keeps_concrete_host() {
    let slot = BackendUrl::from_listen_host("127.0.0.1", 8180);
    assert_eq!(
        slot.set_from_listen_url("http://192.168.1.5:8180"),
        "http://192.168.1.5:8180"
    );
    assert_eq!(slot.get(), "http://192.168.1.5:8180");
}
