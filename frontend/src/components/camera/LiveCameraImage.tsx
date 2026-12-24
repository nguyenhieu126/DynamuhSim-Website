import { useEffect, useRef, useState } from "react";
import { Empty } from "../common/UI";

/** Separate from telemetry URLs: one decoded frame in flight per connection. */
export function LiveCameraImage({ channel, onFps }: { channel: "rgb" | "depth"; onFps: (channel: "rgb" | "depth", fps: number | null) => void }) {
  const [src, setSrc] = useState("");
  const image = useRef<HTMLImageElement>(null);
  const report = useRef(onFps);
  report.current = onFps;
  useEffect(() => {
    let stopped = false;
    let firstFrame = 0;
    let frames = 0;
    let socket: WebSocket | undefined;
    let retry: number | undefined;
    let expiry: number | undefined;
    let displayed = "";
    let pending = "";
    const clear = () => {
      window.clearTimeout(expiry);
      firstFrame = frames = 0;
      report.current(channel, null);
      if (displayed) URL.revokeObjectURL(displayed);
      if (pending) URL.revokeObjectURL(pending);
      displayed = pending = "";
      setSrc("");
    };
    const connect = () => {
      const url = new URL(import.meta.env.VITE_WS_URL ||
        `${import.meta.env.VITE_API_BASE_URL || window.location.origin}/ws/telemetry`, window.location.origin);
      url.protocol = ["https:", "wss:"].includes(url.protocol) ? "wss:" : "ws:";
      url.pathname = url.pathname.replace(/\/telemetry\/?$/, `/camera/${channel}`);
      url.search = "";
      const connection = new WebSocket(url);
      socket = connection;
      connection.binaryType = "blob";
      connection.onmessage = async (event) => {
        if (stopped) return;
        window.clearTimeout(expiry);
        if (!(event.data instanceof Blob)) {
          clear();
          if (connection.readyState === WebSocket.OPEN) connection.send("next");
          return;
        }
        const frame = URL.createObjectURL(event.data);
        pending = frame;
        const decoder = new Image();
        decoder.src = frame;
        try {
          await decoder.decode();
          if (stopped || connection.readyState !== WebSocket.OPEN) return;
          const old = displayed;
          displayed = frame;
          pending = "";
          setSrc(frame);
          const now = performance.now();
          if (!firstFrame) firstFrame = now;
          else frames++;
          if (now - firstFrame >= 1000) {
            report.current(channel, Math.round(frames * 10000 / (now - firstFrame)) / 10);
            firstFrame = now;
            frames = 0;
          }
          // Update the DOM before acknowledging, keeping the old image until decode.
          if (image.current) image.current.src = frame;
          if (old) URL.revokeObjectURL(old);
          connection.send("next");
          expiry = window.setTimeout(clear, 3500);
        } catch { connection.close(); }
        finally {
          if (displayed !== frame) {
            URL.revokeObjectURL(frame);
            if (pending === frame) pending = "";
          }
        }
      };
      connection.onclose = (event) => {
        clear();
        if (!stopped && !document.hidden && event.code !== 1008) retry = window.setTimeout(connect, 2000);
      };
    };
    const visibility = () => {
      window.clearTimeout(retry);
      if (document.hidden) {
        if (socket) { socket.onclose = null; socket.close(); }
        clear();
      }
      else if (!stopped) connect();
    };
    if (!document.hidden) connect();
    document.addEventListener("visibilitychange", visibility);
    return () => {
      stopped = true;
      window.clearTimeout(retry);
      document.removeEventListener("visibilitychange", visibility);
      if (socket) { socket.onclose = null; socket.close(); }
      clear();
    };
  }, [channel]);
  return src ? <img ref={image} src={src} alt={`Camera ${channel === "rgb" ? "RGB" : "độ sâu"} trực tiếp`} />
    : <Empty title="Chưa nhận được hình camera" detail="Đang chờ khung hình mới." />;
}
