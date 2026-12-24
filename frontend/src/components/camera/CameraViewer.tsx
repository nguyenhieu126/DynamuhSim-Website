import { LiveCameraImage } from "./LiveCameraImage";
import { Camera, Maximize2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRobot } from "../../contexts/RobotContext";
import { Badge, Button, Card, Empty } from "../common/UI";
import { objectLabel } from "../../services/vietnamese";
import dashboardScene from "../../assets/dashboard-scene.png";
import manualScene from "../../assets/manual-control-scene.png";
import aiScene from "../../assets/ai-monitoring-scene.png";
import sensorDepth from "../../assets/sensors-telemetry-depth.svg";
import dashboardDepth from "../../assets/dashboard-depth.svg";

export function CameraViewer({
  variant = "dashboard",
  depthOnly = false,
  selectable = false,
  selected = 1,
  onSelect,
}: {
  variant?: "dashboard" | "manual" | "ai" | "sensor";
  depthOnly?: boolean;
  selectable?: boolean;
  selected?: number;
  onSelect?: (id: number) => void;
}) {
  const { mode, telemetry } = useRobot();
  const [view, setView] = useState<"rgb" | "depth">(depthOnly ? "depth" : "rgb");
  const [imageFailed, setImageFailed] = useState(false);
  const [fps, setFps] = useState<{ rgb: number | null; depth: number | null }>({ rgb: null, depth: null });
  const onFps = useCallback((channel: "rgb" | "depth", value: number | null) => {
    setFps(previous => previous[channel] === value ? previous : { ...previous, [channel]: value });
  }, []);
  const rate = (value: number | null) => value === null ? "—" : value.toFixed(1);
  const fpsLabel = `${rate(fps[view])} FPS`;

  const root = useRef<HTMLDivElement>(null);
  const camera = telemetry?.camera;
  const title = view === "depth"
    ? "Camera độ sâu"
    : variant === "ai"
      ? "Camera RGB · Nhận diện"
      : "Camera trực tiếp";
  const scene =
    variant === "manual"
      ? manualScene
      : variant === "ai"
        ? aiScene
        : dashboardScene;
  const rgbAvailable = mode === "demo" || (camera?.rgb && camera.rgbUrl);
  const depthAvailable = mode === "demo" || (camera?.depth && camera.depthUrl);
  const available = view === "rgb" ? rgbAvailable : depthAvailable;
  useEffect(
    () => setImageFailed(false),
    [mode, camera?.rgbUrl, camera?.depthUrl],
  );
  return (
    <Card
      title={title}
      icon={Camera}
      className={`camera-card ${variant}`}
      action={
        <>
          <Badge tone={mode === "demo" ? "purple" : "neutral"}>
            {mode === "demo"
              ? "DEMO image"
              : fpsLabel}
          </Badge>
          {!depthOnly && (
            <div className="segmented camera-tabs">
              {(["rgb", "depth"] as const).map((v) => (
                <button
                  key={v}
                  aria-pressed={view === v}
                  className={view === v ? "active" : ""}
                  onClick={() => {
                    setView(v);
                    setImageFailed(false);
                  }}
                >
                  {v === "rgb" ? "RGB" : "Độ sâu"}
                </button>
              ))}
            </div>
          )}
          <Button
            className="icon-button"
            aria-label="Xem camera toàn màn hình"
            onClick={() =>
              void root.current?.requestFullscreen().catch(() => {})
            }
          >
            <Maximize2 size={15} />
          </Button>
        </>
      }
    >
      <div
        ref={root}
        className={`camera-viewport ${variant === "manual" ? "tall" : ""}`}
      >
        {!available || imageFailed ? (
          <Empty
            title={imageFailed ? "Lỗi luồng camera" : "Chưa có hình camera"}
            detail="Robot hiện không gửi hình ảnh."
          />
        ) : (
          <>
            {view === "rgb" ? (
              <div key="rgb" className="camera-pane">
                {mode === "demo" && variant === "manual" ? (
                  <svg
                    className="manual-reference"
                    viewBox="94 88 228 150"
                    preserveAspectRatio="xMidYMid slice"
                    role="img"
                    aria-label="Robot camera photograph from the Stitch reference"
                  >
                    <image
                      href={manualScene}
                      x="0"
                      y="0"
                      width="512"
                      height="364"
                    />
                  </svg>
                ) : mode === "live" && rgbAvailable ? (
                  <LiveCameraImage channel="rgb" onFps={onFps} />
                ) : rgbAvailable ? (
                  <img
                    src={mode === "demo" ? scene : camera?.rgbUrl || ""}
                    onError={() => setImageFailed(true)}
                    alt={
                      mode === "demo"
                        ? "Stitch reference scene · simulated camera"
                        : "Backend RGB stream"
                    }
                  />
                ) : (
                  <Empty
                    title="Chưa có luồng RGB"
                    detail="Robot chỉ đang gửi ảnh độ sâu."
                  />
                )}
                {rgbAvailable &&
                  (variant === "ai" || variant === "dashboard") &&
                  telemetry?.tracks
                    .slice(0, variant === "ai" ? 3 : 1)
                    .map((o) => (
                      <button
                        disabled={!selectable}
                        aria-label={`Chọn ${objectLabel(o.label)} ${o.id}`}
                        key={o.id}
                        className={`detection-box ${o.risk.toLowerCase()} ${selected === o.id ? "selected" : ""}`}
                        style={{
                          left: `${o.box[0]}%`,
                          top: `${o.box[1]}%`,
                          width: `${o.box[2]}%`,
                          height: `${o.box[3]}%`,
                        }}
                        onClick={() => onSelect?.(o.id)}
                      >
                        <span>
                          #{o.id} {objectLabel(o.label)} · {o.confidence.toFixed(2)}
                        </span>
                      </button>
                    ))}
              </div>
            ) : (
              <div key="depth" className="camera-pane depth-pane">
                {mode === "demo" ? (
                  <>
                    <img
                      src={variant === "sensor" ? sensorDepth : dashboardDepth}
                      alt="Illustrative pseudocolor depth map"
                    />
                    <div className="depth-scale">
                      <span>5.0 m</span>
                      <i />
                      <span>0.0 m</span>
                    </div>
                  </>
                ) : camera?.depth && camera.depthUrl ? (
                  <LiveCameraImage channel="depth" onFps={onFps} />
                ) : (
                  <Empty title="Chưa có luồng độ sâu" />
                )}
              </div>
            )}
            <div className="camera-hud">
              {mode === "demo"
                ? "REFERENCE IMAGE · NOT A LIVE STREAM"
                : `TRỰC TIẾP · ${fpsLabel}`}
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
