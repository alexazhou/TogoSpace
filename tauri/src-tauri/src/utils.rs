use std::io::{BufRead, BufReader, Read};
use std::process::Child;
use std::sync::Arc;
use std::time::Duration;

/// 把监听地址转换成前端可访问的 URL：通配地址映射回回环 `127.0.0.1`，非通配 IPv6 字面量补方括号。
pub fn generate_client_url(host: &str, port: u16) -> String {
    let trimmed = host.trim();
    let client_host = if matches!(trimmed, "" | "0.0.0.0" | "::" | "[::]" | "0:0:0:0:0:0:0:0" | "*") {
        "127.0.0.1"
    } else {
        trimmed
    };
    let authority = if client_host.contains(':') && !client_host.starts_with('[') {
        format!("[{}]", client_host)
    } else {
        client_host.to_string()
    };
    format!("http://{}:{}", authority, port)
}

/// 把后端 `READY url=…` 上报的监听地址归一成客户端可用 base URL；解析失败原样返回。
pub fn normalize_client_url(url: &str) -> String {
    let raw = url.trim();
    let Some(rest) = raw.strip_prefix("http://") else {
        return raw.to_string();
    };
    let authority = rest.split('/').next().unwrap_or(rest);
    let Some((host, port)) = authority.rsplit_once(':') else {
        return raw.to_string();
    };
    if port.contains(']') {
        return raw.to_string();
    }
    let Ok(port) = port.parse::<u16>() else {
        return raw.to_string();
    };
    generate_client_url(host, port)
}

/// 子进程 stdio 的来源流
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StdioStream {
    Stdout,
    Stderr,
}

impl StdioStream {
    /// 日志前缀用的大写名（STDOUT / STDERR）
    pub fn label(self) -> &'static str {
        match self {
            StdioStream::Stdout => "STDOUT",
            StdioStream::Stderr => "STDERR",
        }
    }
}

/// 子进程被接成管道的 stdio 上发生的事件
#[derive(Debug)]
pub enum StdioEvent {
    ReaderStarted(StdioStream),
    Line(StdioStream, String),
    ReadError(StdioStream, String),
    ReaderFinished(StdioStream),
    Exited(i32),
}

/// 接管子进程被接成管道的 stdout / stderr，并等待子进程退出。
///
/// **被接成管道的 stdio 必须有人读**：无人读取时，子进程写满该管道缓冲区
/// （Windows 上默认约 64 KiB）后就会阻塞在写上，后端会表现为「卡死」。
/// 因此两路的读取循环都只在读到 EOF 时结束，中途读取出错只上报、不退出。
pub fn watch_piped_stdio<P>(child: Child, on_event: P)
where
    P: Fn(StdioEvent) + Send + Sync + 'static,
{
    let mut child = child;
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let on_event = Arc::new(on_event);

    if let Some(stderr) = stderr {
        let on_event = Arc::clone(&on_event);
        std::thread::spawn(move || read_lines(stderr, StdioStream::Stderr, &*on_event));
    }

    std::thread::spawn(move || {
        if let Some(stdout) = stdout {
            read_lines(stdout, StdioStream::Stdout, &*on_event);
        }
        // stdout 结束意味着子进程已经退出
        if let Ok(status) = child.wait() {
            on_event(StdioEvent::Exited(status.code().unwrap_or(1)));
        }
    });
}

/// 逐行读取一路管道，直到 EOF。除进程退出外绝不停下，否则写端会重新被阻塞。
fn read_lines<P>(reader: impl Read, stream: StdioStream, on_event: &P)
where
    P: Fn(StdioEvent),
{
    on_event(StdioEvent::ReaderStarted(stream));

    let mut reader = BufReader::new(reader);
    let mut buffer = Vec::new();
    loop {
        buffer.clear();
        // 用 read_until 而非 BufRead::lines()：非 UTF-8 字节在 lines() 下会整行丢失
        match reader.read_until(b'\n', &mut buffer) {
            Ok(0) => break,
            Ok(_) => on_event(StdioEvent::Line(
                stream,
                String::from_utf8_lossy(&buffer).trim_end().to_string(),
            )),
            Err(e) => {
                on_event(StdioEvent::ReadError(stream, e.to_string()));
                // 出错也不结束循环：一旦停下，该管道会重新变成无人消费的写端
                std::thread::sleep(Duration::from_millis(10));
            }
        }
    }

    on_event(StdioEvent::ReaderFinished(stream));
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::{Command, Stdio};
    use std::sync::Mutex;

    #[test]
    fn client_url_maps_wildcard_host_to_loopback() {
        assert_eq!(generate_client_url("0.0.0.0", 8180), "http://127.0.0.1:8180");
        assert_eq!(generate_client_url("127.0.0.1", 4321), "http://127.0.0.1:4321");
    }

    #[test]
    fn client_url_normalizes_wildcard_and_ipv6() {
        for host in ["0.0.0.0", "::", "[::]", "0:0:0:0:0:0:0:0", "*", "", " 0.0.0.0 "] {
            assert_eq!(generate_client_url(host, 8180), "http://127.0.0.1:8180");
        }
        assert_eq!(generate_client_url("192.168.1.5", 8180), "http://192.168.1.5:8180");
        assert_eq!(generate_client_url("myhost.local", 8180), "http://myhost.local:8180");
        assert_eq!(generate_client_url("::1", 8180), "http://[::1]:8180");
        assert_eq!(generate_client_url("[::1]", 8180), "http://[::1]:8180");
    }

    #[test]
    fn normalize_client_url_handles_valid_and_invalid_inputs() {
        assert_eq!(normalize_client_url("http://0.0.0.0:8180"), "http://127.0.0.1:8180");
        assert_eq!(normalize_client_url("http://[::]:8180/"), "http://127.0.0.1:8180");
        assert_eq!(normalize_client_url("http://192.168.1.5:8180"), "http://192.168.1.5:8180");
        assert_eq!(normalize_client_url("http://[::1]:8180"), "http://[::1]:8180");
        for raw in ["", "not-a-url", "http://0.0.0.0", "http://[::1]", "http://0.0.0.0:abc", "https://x:1"] {
            assert_eq!(normalize_client_url(raw), raw.trim());
        }
    }

    #[cfg(unix)]
    #[test]
    fn drains_both_pipes_and_reports_exit_code() {
        let child = Command::new("sh")
            .arg("-c")
            .arg("i=0; while [ $i -lt 2000 ]; do echo line-$i; i=$((i+1)); done; echo boom >&2; exit 3")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("spawn test child");

        let events = Arc::new(Mutex::new(Vec::new()));
        let collected = Arc::clone(&events);
        watch_piped_stdio(child, move |event| {
            collected.lock().unwrap().push(event);
        });

        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        loop {
            if events
                .lock()
                .unwrap()
                .iter()
                .any(|event| matches!(event, StdioEvent::Exited(_)))
            {
                break;
            }
            assert!(std::time::Instant::now() < deadline, "child did not exit in time");
            std::thread::sleep(Duration::from_millis(10));
        }

        let events = events.lock().unwrap();
        let stdout_lines = events
            .iter()
            .filter(|event| matches!(event, StdioEvent::Line(StdioStream::Stdout, _)))
            .count();
        let stderr_lines = events
            .iter()
            .filter(|event| matches!(event, StdioEvent::Line(StdioStream::Stderr, _)))
            .count();
        let exit_code = events.iter().find_map(|event| match event {
            StdioEvent::Exited(code) => Some(*code),
            _ => None,
        });

        assert_eq!(stdout_lines, 2000);
        assert_eq!(stderr_lines, 1);
        assert_eq!(exit_code, Some(3));
    }
}
