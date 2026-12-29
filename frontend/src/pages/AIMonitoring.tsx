import {
  Camera,
  Crosshair,
  Eye,
  Layers,
  ShieldAlert,
  Target,
  Users,
} from "lucide-react";
import { useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { CameraViewer } from "../components/camera/CameraViewer";
import {
  Badge,
  Card,
  DataTable,
  Empty,
  Metric,
  num,
} from "../components/common/UI";
import { objectLabel, riskLabel } from "../services/vietnamese";
import { SocialDecisionLine } from "../components/robot/SocialDecisionLine";
import { NotificationHistory } from "../components/notifications/NotificationHistory";
function RiskView({
  selected,
  onSelect,
}: {
  selected: number;
  onSelect: (id: number) => void;
}) {
  const { telemetry, mode } = useRobot();
  if (!telemetry?.tracks.length) return <Empty title="Chưa theo dõi đối tượng nào" />;
  const positionedTracks = telemetry.tracks.filter((o) => o.position);
  if (!positionedTracks.length)
    return (
      <Empty
        title="Chưa có vị trí đối tượng"
        detail="Chỉ có khoảng cách thì chưa vẽ được vị trí và hướng đi."
      />
    );
  return (
    <div className="risk-layout">
      <svg
        className="risk-view"
        viewBox="0 0 280 280"
        role="img"
        aria-label={"Đối tượng đang theo dõi và hướng đi dự đoán quanh robot"}
      >
        <defs>
          <pattern
            id="risk-grid"
            width="35"
            height="35"
            patternUnits="userSpaceOnUse"
          >
            <path d="M35 0H0V35" fill="none" stroke="#294663" />
          </pattern>
        </defs>
        <rect width="280" height="280" fill="#0b2038" rx="8" />
        <rect width="280" height="280" fill="url(#risk-grid)" />
        {[
          [170, "#10b981"],
          [115, "#f59e0b"],
          [60, "#ef4444"],
        ].map(([r, c]) => (
          <path
            key={r}
            d={`M140 245 L${140 - Number(r) * 0.75} ${245 - Number(r) * 0.66} A${r} ${r} 0 0 1 ${140 + Number(r) * 0.75} ${245 - Number(r) * 0.66}Z`}
            fill={String(c)}
            opacity=".22"
          />
        ))}
        {positionedTracks.map((o) => {
          const x = 140 + o.position![0] * 48;
          const y = 245 - o.position![1] * 48;
          return (
            <g
              key={o.id}
              onClick={() => onSelect(o.id)}
              style={{ cursor: "pointer" }}
            >
              {o.predicted.length > 0 && (
                <path
                  d={`M${x},${y} ${o.predicted.map((p) => `L${140 + p[0] * 48},${245 - p[1] * 48}`).join(" ")}`}
                  stroke={o.risk === "High" ? "#ff6175" : "#4ade80"}
                  strokeWidth="2"
                  strokeDasharray="5 4"
                />
              )}
              <circle
                cx={x}
                cy={y}
                r={selected === o.id ? 18 : 14}
                fill={
                  o.risk === "High"
                    ? "#ef4444"
                    : o.risk === "Low"
                      ? "#10b981"
                      : "#1769e0"
                }
                stroke="white"
                strokeWidth="2"
              />
              <text
                x={x}
                y={y + 4}
                fill="white"
                fontSize="12"
                textAnchor="middle"
              >
                #{o.id}
              </text>
            </g>
          );
        })}
        <rect
          x="127"
          y="232"
          width="26"
          height="24"
          rx="5"
          fill="#1769e0"
          stroke="white"
        />
        <text x="140" y="273" fill="#a5bad4" fontSize="10" textAnchor="middle">
          X (m) · Y (m) · so với robot
        </text>
      </svg>
      <div className="risk-legend">
        <Badge tone="red">Nguy cơ cao</Badge>
        <Badge tone="amber">Cần chú ý</Badge>
        <Badge tone="green">Nguy cơ thấp</Badge>
        <p className="small muted">
          Nét đứt là hướng đi dự đoán, khi có dữ liệu.
        </p>
      </div>
    </div>
  );
}
export default function AIMonitoring() {
  const { mode, telemetry } = useRobot();
  const [selected, setSelected] = useState(1);
  const tracks = mode === "demo" || telemetry?.aiAvailable ? telemetry?.tracks : undefined;
  const target = tracks?.find((o) => o.id === selected);
  const demo = mode === "demo";
  return (
    <div className="page-stack">
      <div className="page-heading">
        <Eye />
        <div>
          <h1>Giám sát AI</h1>
          <p>
            Phát hiện người, theo dõi vật thể và dự đoán hướng đi
          </p>
        </div>
        <Badge tone={telemetry?.aiAvailable ? "green" : "neutral"}>{telemetry?.aiAvailable ? "AI đang chạy" : "AI chưa chạy"}</Badge>
      </div>
      <SocialDecisionLine />
      <div className="grid grid-five">
        <Metric
          label="FPS"
          value={demo ? "30.1" : num(telemetry?.camera.fps, 1)}
          detail={demo ? "Mô phỏng" : "Tốc độ hình từ robot"}
          icon={Camera}
        />
        <Metric
          label="Phát hiện"
          value={tracks?.length ?? "—"}
          detail={demo ? "Mô phỏng" : "Trong khung hình"}
          icon={Crosshair}
        />
        <Metric
          label="Đang theo dõi"
          value={tracks?.length ?? "—"}
          detail={tracks?.map((o) => `#${o.id}`).join(", ") || "Chưa có"}
          icon={Users}
        />
        <Metric
          label="Nguy cơ va chạm"
          value={demo ? "0.78" : (target ? riskLabel[target.risk] : "—")}
          detail={demo ? "Mô phỏng" : "Của đối tượng đang chọn"}
          icon={ShieldAlert}
          tone={demo || target?.risk === "High" ? "red-text" : undefined}
        />
        <Metric
          label="Độ tin cậy TB"
          value={
            tracks?.length
              ? num(
                  tracks.reduce((sum, t) => sum + t.confidence, 0) /
                    tracks.length,
                )
              : "—"
          }
          detail={demo ? "Mô phỏng" : "Trung bình các đối tượng"}
          icon={Target}
        />
      </div>
      <div className="grid ai-vision">
        <CameraViewer
          variant="ai"
          selectable
          selected={selected}
          onSelect={setSelected}
        />
        <div className="page-stack">
          {demo && <CameraViewer variant="ai" depthOnly />}
          <Card
            title={`Chi tiết đối tượng${target ? ` #${selected}` : ""}`}
            icon={Users}
          >
            {target ? (
              <dl className="detection-info">
                <div>
                  <dt>Loại</dt>
                  <dd>{objectLabel(target.label)}</dd>
                </div>
                <div>
                  <dt>Khoảng cách</dt>
                  <dd>{num(target.distance, 2, "m")}</dd>
                </div>
                <div>
                  <dt>Mã</dt>
                  <dd>#{target.id}</dd>
                </div>
                <div>
                  <dt>Vận tốc (ước tính)</dt>
                  <dd>{num(target.velocity, 2, "m/s")}</dd>
                </div>
                <div>
                  <dt>Độ tin cậy</dt>
                  <dd>{num(target.confidence)}</dd>
                </div>
                <div>
                  <dt>Nguy cơ va chạm</dt>
                  <dd>
                    <Badge
                      tone={
                        target.risk === "High"
                          ? "red"
                          : target.risk === "Medium"
                            ? "amber"
                            : "green"
                      }
                    >
                      {riskLabel[target.risk]}
                    </Badge>
                  </dd>
                </div>
              </dl>
            ) : (
              <Empty title="Chưa chọn đối tượng" />
            )}
          </Card>
        </div>
      </div>
      <div className="grid ai-bottom">
        <Card title="Nhìn từ trên và vùng nguy hiểm" icon={Layers}>
          <RiskView selected={selected} onSelect={setSelected} />
        </Card>
        <Card title="Danh sách đối tượng" icon={Users}>
          <DataTable
            columns={["Mã", "Loại", "Khoảng cách", "Vận tốc", "Nguy cơ", "Tin cậy"]}
            rows={
              tracks?.map((o) => [
                <button
                  className="text-button"
                  onClick={() => setSelected(o.id)}
                >
                  #{o.id}
                </button>,
                objectLabel(o.label),
                num(o.distance, 2, "m"),
                num(o.velocity, 2, "m/s"),
                <Badge
                  tone={
                    o.risk === "High"
                      ? "red"
                      : o.risk === "Low"
                        ? "green"
                        : "amber"
                  }
                >
                  {riskLabel[o.risk]}
                </Badge>,
                num(o.confidence),
              ]) || []
            }
          />
          <p className="muted small">
            Khoảng cách và vận tốc là giá trị ước tính.
          </p>
        </Card>
      </div>
      <NotificationHistory />
    </div>
  );
}
