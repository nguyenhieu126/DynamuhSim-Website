import { LocateFixed, Maximize2, Minus, Plus } from "lucide-react";
import { useRef, useState } from "react";
import map from "../../assets/mapping-navigation-map.svg";
import miniMap from "../../assets/dashboard-map.svg";
import { useRobot } from "../../contexts/RobotContext";
import type { RobotPose } from "../../types/robot";
import { Badge, Button, Empty } from "../common/UI";
import { LiveMap, type MapMark } from "./LiveMap";
export function MapViewer({
  compact = false,
  goal,
  initialPose,
  onSelectPose,
  showKeepout = true,
  showCostmap = false,
  showAiHumans = true,
  showFusedObjects = true,
  marks,
}: {
  compact?: boolean;
  goal?: RobotPose | null;
  initialPose?: RobotPose | null;
  onSelectPose?: (pose: { x: number; y: number; yaw?: number }) => void;
  showKeepout?: boolean;
  showCostmap?: boolean;
  showAiHumans?: boolean;
  showFusedObjects?: boolean;
  marks?: MapMark[];
}) {
  const { mode, telemetry } = useRobot();
  const [zoom, setZoom] = useState(1);
  const root = useRef<HTMLDivElement>(null);
  if (mode !== "demo")
    return telemetry?.map ? (
      <LiveMap
        grid={telemetry.map}
        keepoutMap={telemetry.keepoutMap}
        costmap={telemetry.costmap}
        socialTracks={telemetry.socialTracks}
        fusedObjects={telemetry.fusedObjects}
        showKeepout={showKeepout}
        showCostmap={showCostmap}
        showAiHumans={showAiHumans}
        showFusedObjects={showFusedObjects}
        pose={telemetry.pose}
        lidar={telemetry.lidar}
        path={telemetry.navigation.pathFrame === telemetry.map.frame ? telemetry.navigation.plannedPath : undefined}
        goal={goal}
        initialPose={initialPose}
        onSelectPose={onSelectPose}
        marks={marks}
        compact={compact}
      />
    ) : (
      <Empty
        title="Chưa có bản đồ"
        detail="Robot chưa gửi bản đồ mới."
      />
    );
  return (
    <div className={`map-viewer ${compact ? "compact" : ""}`} ref={root}>
      <img
        style={{ transform: `scale(${zoom})` }}
        src={compact ? miniMap : map}
        alt="Demo occupancy grid with robot pose, planned path, current trajectory and goal"
      />
      <div className="map-tools">
        <Button
          className="icon-button"
          aria-label="Fullscreen map"
          onClick={() => void root.current?.requestFullscreen().catch(() => {})}
        >
          <Maximize2 size={16} />
        </Button>
        {!compact && (
          <>
            <Button
              className="icon-button"
              aria-label="Zoom in"
              onClick={() => setZoom((z) => Math.min(2.5, z + 0.25))}
            >
              <Plus size={18} />
            </Button>
            <Button
              className="icon-button"
              aria-label="Zoom out"
              onClick={() => setZoom((z) => Math.max(0.75, z - 0.25))}
            >
              <Minus size={18} />
            </Button>
            <Button
              className="icon-button"
              aria-label="Center map"
              onClick={() => setZoom(1)}
            >
              <LocateFixed size={18} />
            </Button>
          </>
        )}
      </div>
      <div className="map-demo">
        <Badge tone="purple">DEMO map · illustrative path</Badge>
      </div>
    </div>
  );
}
