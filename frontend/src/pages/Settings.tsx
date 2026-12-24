import {
  Activity,
  Bot,
  Camera,
  Code,
  Cpu,
  Info,
  Link,
  Save,
  Settings as SettingsIcon,
  Shield,
  SlidersHorizontal,
  Undo2,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useBlocker } from "react-router-dom";
import { useRobot } from "../contexts/RobotContext";
import { useAuth } from "../contexts/AuthContext";
import { settingsRequest } from "../services/settings";
import { errorText } from "../services/vietnamese";
import { showToast } from "../services/toasts";
import { useTheme } from "../contexts/ThemeContext";
import { HardwareDiagnostics } from "../components/robot/HardwareDiagnostics";
import { API_BASE } from "../services/providers";
import { Badge, Button, Card, Empty, Notice } from "../components/common/UI";
import {
  defaultSettings,
  numericBounds,
  validateSettings,
  type ConsoleSettings,
} from "../data/settings";
const tabs = [
  ["general", "Chung", SettingsIcon],
  ["connections", "Kết nối", Link],
  ["motion", "Chuyển động", SlidersHorizontal],
  ["sensors", "Cảm biến", Camera],
  ["ai", "AI", Cpu],
  ["safety", "An toàn", Shield],
  ["advanced", "Nâng cao", Code],
] as const;
export default function Settings() {
  const { mode, snapshot, telemetry } = useRobot();
  const { user, can } = useAuth();
  const canEdit = can("edit_settings");
  const { theme, setTheme } = useTheme();
  const [saved, setSaved] = useState({ ...defaultSettings });
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [retry, setRetry] = useState(0);
  const savingRef = useRef(false);
  const [draft, setDraft] = useState(saved);
  const [message, setMessage] = useState("");
  const [active, setActive] = useState("general");
  const dirty = loaded && canEdit && JSON.stringify(draft) !== JSON.stringify(saved);
  const moving =
    !!snapshot?.status.moving ||
    !!(
      telemetry &&
      (telemetry.velocity?.vx || telemetry.velocity?.vy || telemetry.velocity?.wz)
    );
  const locked = !canEdit || mode === "live" || moving || loading || saving || !loaded;
  const blocker = useBlocker(dirty);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);
  useEffect(() => {
    if (blocker.state === "blocked") dialog.current?.showModal();
    else dialog.current?.close();
  }, [blocker.state]);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true); setLoaded(false); setMessage("");
    settingsRequest(undefined, abort.signal).then(data => {
      if (!abort.signal.aborted && data) { setSaved(data); setDraft(data); setLoaded(true); }
    }).catch(failure => {
      if (!abort.signal.aborted) { setMessage(errorText(failure, "Không tải được cài đặt. Hãy thử lại.")); }
    }).finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [user?.id, retry]);
  useEffect(() => { if (!canEdit) setDraft({ ...saved }); }, [canEdit, saved]);
  const update = <K extends keyof ConsoleSettings>(
    key: K,
    value: ConsoleSettings[K],
  ) => { if (!locked) setDraft((d) => ({ ...d, [key]: value })); };
  const numeric = (key: keyof ConsoleSettings, label: string, unit: string) => {
    const bounds = numericBounds[key]!;
    return (
      <label className="setting-field">
        {label}
        <span>
          <input
            aria-label={label}
            type="number"
            required
            min={bounds[0]}
            max={bounds[1]}
            step="any"
            value={Number.isNaN(draft[key]) ? "" : String(draft[key])}
            disabled={locked}
            onChange={(e) => update(key, e.target.valueAsNumber)}
          />
          <small>{unit}</small>
        </span>
      </label>
    );
  };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (savingRef.current) return;
    if (!canEdit) { setMessage("Chỉ quản trị viên được đổi cài đặt hệ thống."); return; }
    if (locked) {
      setMessage(mode === "live" ? "Không lưu được cài đặt phần cứng từ trang này." : "Hãy dừng robot trước khi lưu.");
      return;
    }
    const error = validateSettings(draft);
    if (error) { setMessage(error); return; }
    savingRef.current = true; setSaving(true);
    try {
      await settingsRequest(draft);
      setSaved({ ...draft });
      setMessage("");
      showToast({ key: "settings", tone: "success", title: "Đã lưu cài đặt trên máy chủ", detail: "Cài đặt phần cứng của robot không thay đổi." });
    } catch (failure) {
      setMessage(errorText(failure, "Không lưu được cài đặt. Hãy thử lại."));
    } finally { savingRef.current = false; setSaving(false); }
  };
  const cancel = () => {
    setDraft({ ...saved });
    setMessage("");
  };
  if (loading || !loaded) return <div className="page-stack">
    <div className="page-heading"><SettingsIcon /><div><h1>Cài đặt</h1><p>Cấu hình hệ thống</p></div></div>
    {loading ? <Empty loading title="Đang tải cài đặt" detail="Đang lấy cấu hình hệ thống…" /> : <><Notice critical>{message}</Notice><Button onClick={() => setRetry(value => value + 1)}>Thử lại</Button></>}
  </div>;
  return (
    <form onSubmit={event => void save(event)} className="page-stack">
      <div className="page-heading">
        <SettingsIcon />
        <div>
          <h1>Cài đặt</h1>
          <p>Cấu hình robot, thiết bị, AI và hệ thống</p>
        </div>
        {dirty && <Badge tone="amber">Có thay đổi chưa lưu</Badge>}
      </div>
      <div className="settings-tabs" aria-label="Các mục cài đặt">
        {tabs.map(([id, name, Icon]) => (
          <Button
            key={id}
            variant={active === id ? "primary" : "secondary"}
            onClick={() => {
              setActive(id);
              document
                .getElementById(id)
                ?.scrollIntoView({ behavior: "smooth", block: "center" });
            }}
          >
            <Icon size={18} />
            {name}
          </Button>
        ))}
      </div>
      {!canEdit && <Notice>Chỉ quản trị viên được đổi cài đặt hệ thống.</Notice>}
      {message && <Notice critical>{message}</Notice>}
      {mode === "live" && (
        <Notice>
          Hiệu chỉnh motor và thông số an toàn được đặt trên robot, không đổi được ở đây.
        </Notice>
      )}
      <div className="grid settings-grid">
        <div className="page-stack">
          <Card id="general" title="Cài đặt chung" icon={Info}>
            <p className="muted small">Thông tin cơ bản của robot</p>
            <label className="setting-field">
              Tên robot
              <input
                required
                maxLength={48}
                value={draft.robotName}
                disabled={locked}
                onChange={(e) => update("robotName", e.target.value)}
              />
            </label>
            <div className="setting-field">
              Giao diện
              <div className="segmented">
                <button
                  type="button"
                  className={theme === "light" ? "active" : ""}
                  onClick={() => setTheme("light")}
                >
                  Sáng
                </button>
                <button
                  type="button"
                  className={theme === "dark" ? "active" : ""}
                  onClick={() => setTheme("dark")}
                >
                  Tối
                </button>
              </div>
            </div>
            <p className="small muted">
              Đổi giao diện có hiệu lực ngay trên trình duyệt này.
            </p>
          </Card>
          <Card id="connections" title="Kết nối" icon={Link}>
            <p className="muted small">
              Trạng thái kết nối các thành phần
            </p>
            <div className="connection-list">
              {[
                ["Jetson Orin Nano", "Máy tính trên robot"],
                ["ESP32-S3", "micro-ROS qua USB"],
                ["Máy chủ (API)", API_BASE || "Cùng địa chỉ, /api"],
                ["ROS 2 (Jazzy)", "Cầu nối ROS"],
              ].map(([name, detail], i) => (
                <div key={name}>
                  <Cpu size={22} />
                  <div>
                    <strong>{name}</strong>
                    <span>{detail}</span>
                  </div>
                  <Badge>
                    {i === 2
                      ? mode === "demo"
                        ? "Không dùng"
                        : snapshot
                          ? "Kết nối"
                          : "Mất kết nối"
                      : (i === 0 ? snapshot?.bridge?.connected : i === 1 ? snapshot?.status.hardwareConnected : snapshot?.status.rosConnected) ? "Kết nối" : "Mất kết nối"}
                  </Badge>
                </div>
              ))}
            </div>
            <HardwareDiagnostics />
          </Card>
          <Card id="advanced" title="Nâng cao" icon={Code}>
            <dl>
              <div>
                <dt>Mã robot</dt>
                <dd className="mono">PBL6-01</dd>
              </div>
              <div>
                <dt>Bộ chuyển cài đặt</dt>
                <dd>Chưa cấu hình</dd>
              </div>
              <div>
                <dt>Lệnh phần cứng từ trang này</dt>
                <dd>Tắt</dd>
              </div>
              <div>
                <dt>Nơi lưu cấu hình</dt>
                <dd>Máy chủ</dd>
              </div>
            </dl>
            <p className="muted small">
              Địa chỉ kết nối đặt trong biến môi trường. Mật khẩu và khóa không bao
              giờ lưu trong trình duyệt.
            </p>
          </Card>
        </div>
        <div className="page-stack">
          <Card id="motion" title="Chuyển động" icon={SlidersHorizontal}>
            <p className="muted small">
              Thông số chuyển động và bánh mecanum
            </p>
            <div className="grid grid-two motion-fields">
              <div>
                {numeric("maxSpeed", "Tốc độ tối đa", "m/s")}
                {numeric("maxAcceleration", "Gia tốc tối đa", "m/s²")}
              </div>
              <div>
                <h3>Thông số bánh mecanum</h3>
                {numeric("wheelRadius", "Bán kính bánh (r)", "m")}
                {numeric("robotLength", "Chiều dài robot (L)", "m")}
                {numeric("robotWidth", "Chiều rộng robot (W)", "m")}
              </div>
            </div>
          </Card>
          <div className="grid grid-two">
            <Card id="sensors" title="Cảm biến" icon={Camera}>
              <p className="muted small">Hiệu chỉnh cảm biến</p>
              <div className="calibration-list">
                {[
                  "LiDAR",
                  "Camera độ sâu",
                  "IMU (ICM-20948)",
                  "Encoder bánh xe",
                ].map((name) => (
                  <div key={name}>
                    <span>{name}</span>
                    <Badge>Chưa kiểm tra</Badge>
                    <Button
                      disabled
                      title="Cần dịch vụ hiệu chỉnh trên robot"
                    >
                      Hiệu chỉnh
                    </Button>
                  </div>
                ))}
              </div>
            </Card>
            <Card id="ai" title="Cấu hình AI" icon={Cpu}>
              <label className="setting-field">
                Mô hình AI
                <select
                  value={draft.aiModel}
                  disabled={locked}
                  onChange={(e) => update("aiModel", e.target.value)}
                >
                  <option value="YOLOv8 (Human Detection)">YOLOv8 (phát hiện người)</option>
                  <option>MobileNet-SSD</option>
                  <option>Faster R-CNN</option>
                </select>
              </label>
              <label className="setting-field">
                Độ tin cậy
                <input
                  aria-label="Ngưỡng tin cậy"
                  type="range"
                  min=".1"
                  max="1"
                  step=".01"
                  value={draft.confidence}
                  disabled={locked}
                  onChange={(e) => update("confidence", +e.target.value)}
                />
                <output className="mono">{draft.confidence.toFixed(2)}</output>
              </label>
              {(["tracking", "prediction"] as const).map((key) => (
                <label className="setting-field" key={key}>
                  {key === "tracking" ? "Theo dõi" : "Dự đoán hướng đi"}
                  <span>
                    <input
                      type="checkbox"
                      role="switch"
                      checked={draft[key]}
                      disabled={locked}
                      onChange={(e) => update(key, e.target.checked)}
                    />
                    {draft[key] ? "Bật" : "Tắt"}
                  </span>
                </label>
              ))}
              <p className="small muted">
                Chỉ để xem trước; dịch vụ AI cấu hình trên robot.
              </p>
            </Card>
          </div>
          <Card id="safety" title="An toàn" icon={Shield}>
            <p className="muted small">Thời gian chờ, watchdog và giới hạn an toàn</p>
            <Notice>
              {moving
                ? "Đang khóa vì robot đang chạy."
                : "Các mục này tự khóa khi robot chạy."}
            </Notice>
            <div className="grid safety-grid">
              <div>
                {numeric("commandTimeout", "Thời gian chờ lệnh", "s")}
                {numeric("watchdogTimeout", "Thời gian watchdog", "s")}
                <label className="setting-field">
                  Tự dừng khi mất kết nối
                  <span>
                    <input
                      type="checkbox"
                      role="switch"
                      checked={draft.autoStop}
                      disabled
                      title="Bắt buộc bật để an toàn"
                    />
                    Bật
                  </span>
                </label>
                {numeric("safetySpeed", "Giới hạn tốc độ an toàn", "m/s")}
              </div>
              <div className="subcard">
                <h3>Trạng thái an toàn</h3>
                <dl>
                  <div>
                    <dt>Robot đang chạy</dt>
                    <dd>
                      <Badge>
                        {mode === "demo"
                          ? moving
                            ? "Có"
                            : "Không"
                          : moving ? "Có" : snapshot?.status.moving === false ? "Không" : "Chưa rõ"}
                      </Badge>
                    </dd>
                  </div>
                  <div>
                    <dt>Khóa an toàn</dt>
                    <dd>{locked ? "Đang khóa" : "Đang mở"}</dd>
                  </div>
                  <div>
                    <dt>Watchdog phần cứng</dt>
                    <dd>Chưa kiểm tra</dd>
                  </div>
                </dl>
              </div>
            </div>
          </Card>
          <div className="settings-actions">
            <Button
              onClick={() => {
                if (locked) return;
                setDraft({ ...defaultSettings });
                setMessage("");
                showToast({ key: "settings", tone: "info", title: "Đã nạp giá trị mặc định", detail: "Bấm Lưu để giữ lại." });
              }}
              disabled={locked}
            >
              <Undo2 size={17} />
              Mặc định
            </Button>
            <Button onClick={cancel} disabled={!dirty || saving}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" disabled={!dirty || locked}>
              <Save size={17} />
              {saving ? "Đang lưu…" : "Lưu thay đổi"}
            </Button>
          </div>
        </div>
      </div>
      <dialog
        ref={dialog}
        onCancel={(e) => {
          e.preventDefault();
          if (blocker.state === "blocked") blocker.reset();
        }}
      >
        <h2>Chưa lưu cài đặt</h2>
        <p>Rời trang này và bỏ các thay đổi?</p>
        <div className="button-row">
          <Button
            onClick={() => {
              if (blocker.state === "blocked") blocker.reset();
            }}
          >
            Tiếp tục sửa
          </Button>
          <Button
            variant="danger"
            onClick={() => {
              if (blocker.state === "blocked") blocker.proceed();
            }}
          >
            Bỏ và rời trang
          </Button>
        </div>
      </dialog>
    </form>
  );
}
