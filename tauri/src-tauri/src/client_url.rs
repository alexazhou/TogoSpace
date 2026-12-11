use std::sync::Mutex;

use crate::utils;

/// 前端使用的后端 base URL；内部字段私有，所有写入入口均自动将通配监听地址归一为客户端可连地址。
pub struct BackendUrl(Mutex<String>);

impl BackendUrl {
    pub fn from_listen_host(host: &str, port: u16) -> Self {
        Self(Mutex::new(utils::generate_client_url(host, port)))
    }

    pub fn set_from_listen_url(&self, listen_url: &str) -> String {
        let client_url = utils::normalize_client_url(listen_url);
        if let Ok(mut value) = self.0.lock() {
            *value = client_url.clone();
        }
        client_url
    }

    pub fn get(&self) -> String {
        self.0
            .lock()
            .map(|value| value.clone())
            .unwrap_or_default()
    }
}

#[cfg(test)]
mod tests {
    use super::BackendUrl;

    #[test]
    fn backend_url_normalizes_wildcard_and_preserves_concrete() {
        let slot = BackendUrl::from_listen_host("0.0.0.0", 8180);
        assert_eq!(slot.get(), "http://127.0.0.1:8180");

        assert_eq!(slot.set_from_listen_url("http://0.0.0.0:18324/"), "http://127.0.0.1:18324");
        assert_eq!(slot.set_from_listen_url("http://[::]:9000"), "http://127.0.0.1:9000");
        assert_eq!(slot.set_from_listen_url("http://192.168.1.5:8180"), "http://192.168.1.5:8180");
        assert_eq!(slot.get(), "http://192.168.1.5:8180");
    }
}
