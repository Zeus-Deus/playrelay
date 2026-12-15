//! One blocking I/O worker. No socket, file access or channel waits in a schedule.
use crossbeam_channel::{Receiver, Sender, TryRecvError, bounded};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, ErrorKind, Read, Write},
    net::{Ipv4Addr, TcpStream},
    path::PathBuf,
    thread,
    time::Duration,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ticket {
    v: u8,
    role: String,
    port: u16,
    token: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Request {
    v: u8,
    #[serde(skip, default = "std::time::Instant::now")]
    pub received: std::time::Instant,
    pub id: u64,
    pub role: String,
    pub op: String,
    pub args: Value,
}

pub(crate) struct Link {
    pub requests: Receiver<Request>,
    pub replies: Sender<Value>,
    pub closed: Receiver<io::Result<()>>,
}

impl Link {
    pub fn spawn(path: PathBuf) -> Self {
        let (input, requests) = bounded(32);
        let (replies, output) = bounded(64);
        let (done, closed) = bounded(1);
        thread::spawn(move || {
            let _ = done.try_send(run(path, input, output));
        });
        Self {
            requests,
            replies,
            closed,
        }
    }
}

fn send(socket: &mut TcpStream, message: Value) -> io::Result<()> {
    let mut bytes = serde_json::to_vec(&message)?;
    bytes.push(b'\n');
    if bytes.len() > 2 * 1024 * 1024 {
        return Err(ErrorKind::InvalidData.into());
    }
    socket.write_all(&bytes)
}

fn connect(path: PathBuf) -> io::Result<TcpStream> {
    let mut bytes = Vec::new();
    File::open(path)?.take(1025).read_to_end(&mut bytes)?;
    let ticket: Ticket = serde_json::from_slice(&bytes)?;
    if bytes.len() > 1024
        || ticket.v != 1
        || ticket.role != "adapter"
        || ticket.port == 0
        || ticket.token.len() != 64
        || !ticket.token.bytes().all(|c| c.is_ascii_hexdigit())
    {
        return Err(ErrorKind::InvalidData.into());
    }
    let timeout = Duration::from_secs(2);
    let address = (Ipv4Addr::LOCALHOST, ticket.port).into();
    let mut socket = TcpStream::connect_timeout(&address, timeout)?;
    socket.set_nodelay(true)?;
    socket.set_write_timeout(Some(timeout))?;
    send(
        &mut socket,
        json!({"v":1,"token":ticket.token,"op":"attach","args":{}}),
    )?;
    socket.set_read_timeout(Some(Duration::from_millis(3)))?;
    Ok(socket)
}

fn run(path: PathBuf, input: Sender<Request>, output: Receiver<Value>) -> io::Result<()> {
    let mut socket = connect(path)?;
    let mut attached = false;
    let deadline = std::time::Instant::now() + Duration::from_secs(2);
    let mut line = Vec::new();
    let mut chunk = [0; 4096];
    loop {
        if !attached && std::time::Instant::now() >= deadline {
            return Err(ErrorKind::TimedOut.into());
        }
        loop {
            match output.try_recv() {
                Ok(message) => send(&mut socket, message)?,
                Err(TryRecvError::Disconnected) => return Ok(()),
                Err(TryRecvError::Empty) => break,
            }
        }
        let count = match socket.read(&mut chunk) {
            Ok(0) if attached && line.is_empty() => return Ok(()),
            Ok(0) => return Err(ErrorKind::UnexpectedEof.into()),
            Ok(n) => n,
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => continue,
            Err(e) => return Err(e),
        };
        for part in chunk[..count].split_inclusive(|c| *c == b'\n') {
            if line.len() + part.len() > 64 * 1024 {
                return Err(ErrorKind::InvalidData.into());
            }
            line.extend_from_slice(part);
            if !part.ends_with(b"\n") {
                continue;
            }
            if attached {
                let request: Request = serde_json::from_slice(&line)?;
                if request.v != 1 || !request.args.is_object() {
                    return Err(ErrorKind::InvalidData.into());
                }
                input.try_send(request).map_err(|_| ErrorKind::BrokenPipe)?;
            } else {
                let ack: Value = serde_json::from_slice(&line)?;
                if ack != json!({"v":1,"result":{"lab":false}}) {
                    return Err(ErrorKind::InvalidData.into());
                }
                attached = true;
            }
            line.clear();
        }
    }
}
