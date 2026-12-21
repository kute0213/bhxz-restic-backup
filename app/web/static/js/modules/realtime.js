/**
 * 实时数据订阅：全局共享一条 SSE 连接（/api/stream）。
 *
 * - 多个页面组件同时订阅时只建立一个 EventSource，避免每条页面各占一个服务端线程；
 * - 断线后指数退避重连（1s → 15s），恢复后自动回到 1s；
 * - 解绑后若没有订阅者，主动关闭连接，不占用服务端工作线程。
 */

const listeners = new Set();
let source = null;
let retryTimer = null;
let retryDelay = 1000;

function dispatch(frame) {
  listeners.forEach((handler) => {
    try {
      handler(frame);
    } catch (error) {
      /* 单个订阅者异常不影响其它页面 */
      console.error("realtime handler failed", error);
    }
  });
}

function connect() {
  if (source || !listeners.size) return;
  retryTimer = null;
  source = new EventSource("/api/stream");
  source.addEventListener("metrics", (event) => {
    retryDelay = 1000;
    let frame = null;
    try {
      frame = JSON.parse(event.data);
    } catch (error) {
      return;
    }
    dispatch(frame);
  });
  source.onerror = () => {
    if (source) source.close();
    source = null;
    if (!listeners.size) return;
    if (retryTimer) clearTimeout(retryTimer);
    retryTimer = setTimeout(connect, retryDelay);
    retryDelay = Math.min(retryDelay * 2, 15000);
  };
}

/**
 * 订阅实时帧。
 * @param {(frame: object) => void} handler
 * @returns {() => void} 取消订阅（无订阅者时会关闭连接）
 */
export function subscribeRealtime(handler) {
  listeners.add(handler);
  connect();
  return () => {
    listeners.delete(handler);
    if (listeners.size) return;
    if (retryTimer) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
    if (source) {
      source.close();
      source = null;
    }
  };
}

/** 速率格式化：字节/秒 → 人类可读。 */
export function fmtSpeed(bytesPerSecond) {
  if (bytesPerSecond === null || bytesPerSecond === undefined || Number.isNaN(bytesPerSecond)) return "—";
  const value = Math.max(0, Number(bytesPerSecond));
  const units = ["B/s", "KB/s", "MB/s", "GB/s"];
  let index = 0;
  let current = value;
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024;
    index += 1;
  }
  return `${current >= 100 || index === 0 ? Math.round(current) : current.toFixed(1)} ${units[index]}`;
}

/** 秒数 → "1 小时 3 分" 之类的短文本。 */
export function fmtEta(seconds) {
  if (seconds === null || seconds === undefined || seconds < 0) return "—";
  const total = Math.round(Number(seconds));
  if (total < 60) return `${total} 秒`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes} 分 ${total % 60} 秒`;
  const hours = Math.floor(minutes / 60);
  return `${hours} 小时 ${minutes % 60} 分`;
}
