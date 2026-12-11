use std::sync::Mutex;

use crate::utils;

/// 前端使用的后端 base URL，前端通过 Tauri 命令查询。
///
/// #524/#525：这个槽位是前端 base URL 的**唯一来源**，而写它的两个来源都是「监听地址」——
/// 启动时按端口算出的 `127.0.0.1:<port>`，以及后端 `READY url=` 上报的 `bind_host:port`。
/// `bind_host` 可能是 `0.0.0.0` / `::` 这类**通配地址**，它表示「监听所有网卡」，
/// **不是客户端能连的目标**（macOS/Linux 连它会落到回环，Windows 直接失败）。
///
/// 所以字段是**私有的**，只暴露两个入口，两个入口内部都必定过归一：
/// - [`BackendUrl::from_listen_host`]：拿监听 host/port 构造；
/// - [`BackendUrl::set_from_listen_url`]：拿后端 `READY url=` 覆写。
///
/// 没有「原样写入」的入口 ⇒ 想退回「把监听地址直接当 base URL」的写法会**编译不过**。
/// 这是 #525 要的那一格判据：不靠人记着调用归一，而是让绕过的代码写不出来。
pub struct BackendUrl(Mutex<String>);

impl BackendUrl {
    /// 用**监听地址**（host + port）构造槽位，内部归一到客户端可用地址。
    pub fn from_listen_host(host: &str, port: u16) -> Self {
        Self(Mutex::new(utils::generate_client_url(host, port)))
    }

    /// 用后端 `READY url=` 上报的**监听地址**覆写槽位，返回实际写入的客户端地址（供日志使用）。
    pub fn set_from_listen_url(&self, listen_url: &str) -> String {
        let client_url = utils::normalize_client_url(listen_url);
        if let Ok(mut value) = self.0.lock() {
            *value = client_url.clone();
        }
        client_url
    }

    /// 读取当前 base URL。
    pub fn get(&self) -> String {
        self.0
            .lock()
            .map(|value| value.clone())
            .unwrap_or_default()
    }
}
