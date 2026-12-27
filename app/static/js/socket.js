// WebSocket that reconnects by itself. The browser sends the session cookie and
// Origin header; no token is ever placed in the URL.
export function openSocket(path, { onMessage, onStatus, onDenied }) {
  let socket;
  let timer;
  let attempts = 0;
  let stopped = false;

  function connect() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${location.host}${path}`);
    socket.addEventListener("message", (event) => {
      attempts = 0;
      onStatus?.(true);
      onMessage(JSON.parse(event.data));
    });
    socket.addEventListener("close", (event) => {
      if (stopped) return;
      onStatus?.(false);
      if (event.code === 1008) {
        stopped = true;
        onDenied();
        return;
      }
      timer = setTimeout(connect, Math.min(15000, 1000 * 2 ** attempts++));
    });
  }

  connect();
  return {
    send(payload) {
      if (socket.readyState !== WebSocket.OPEN) return false;
      socket.send(JSON.stringify(payload));
      return true;
    },
    close() {
      stopped = true;
      clearTimeout(timer);
      socket.close();
    },
  };
}
