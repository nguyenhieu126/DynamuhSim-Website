import { useEffect, useRef, useState, type PointerEvent } from "react";
import type { LidarScan, OccupancyGrid, RobotPose, SocialTrack } from "../../types/robot";
import { Badge } from "../common/UI";

export function LiveMap({
  grid,
  keepoutMap,
  costmap,
  socialTracks,
  showKeepout = false,
  showCostmap = false,
  showAiHumans = true,
  pose,
  lidar,
  path,
  goal,
  initialPose,
  onSelectPose,
  compact,
}: {
  grid: OccupancyGrid;
  keepoutMap?: OccupancyGrid | null;
  costmap?: OccupancyGrid | null;
  socialTracks?: SocialTrack[];
  showKeepout?: boolean;
  showCostmap?: boolean;
  showAiHumans?: boolean;
  pose: RobotPose | null;
  lidar?: LidarScan | null;
  path?: RobotPose[];
  goal?: RobotPose | null;
  initialPose?: RobotPose | null;
  onSelectPose?: (selected: { x: number; y: number; yaw?: number }) => void;
  compact: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const dragStart = useRef<{ clientX: number; clientY: number; x: number; y: number } | null>(null);
  const [dragYaw, setDragYaw] = useState<{ x: number; y: number; yaw: number } | null>(null);
  const toCanvasPoint = (pt: { x: number; y: number }) => {
    const yaw = (grid.origin.yaw * Math.PI) / 180;
    const dx = pt.x - grid.origin.x, dy = pt.y - grid.origin.y;
    return {
      x: (Math.cos(yaw) * dx + Math.sin(yaw) * dy) / grid.resolution,
      y: grid.height - (-Math.sin(yaw) * dx + Math.cos(yaw) * dy) / grid.resolution,
    };
  };
  const clientToWorld = (clientX: number, clientY: number, clamp: boolean) => {
    if (!canvas.current || grid.width <= 0 || grid.height <= 0) return null;
    const rect = canvas.current.getBoundingClientRect();
    const scale = Math.min(rect.width / grid.width, rect.height / grid.height);
    if (!Number.isFinite(scale) || scale <= 0) return null;
    const offsetX = (rect.width - grid.width * scale) / 2;
    const offsetY = (rect.height - grid.height * scale) / 2;
    let px = (clientX - rect.left - offsetX) / scale;
    let py = (clientY - rect.top - offsetY) / scale;
    if (!clamp && (px < 0 || px > grid.width || py < 0 || py > grid.height)) return null;
    px = Math.max(0, Math.min(grid.width, px));
    py = Math.max(0, Math.min(grid.height, py));
    const u = px * grid.resolution;
    const v = (grid.height - py) * grid.resolution;
    const yaw = (grid.origin.yaw * Math.PI) / 180;
    const worldX = grid.origin.x + Math.cos(yaw) * u - Math.sin(yaw) * v;
    const worldY = grid.origin.y + Math.sin(yaw) * u + Math.cos(yaw) * v;
    return { x: Number(worldX.toFixed(2)), y: Number(worldY.toFixed(2)) };
  };
  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (!ctx) return;
    const image = ctx.createImageData(grid.width, grid.height);
    const sameGrid = (other?: OccupancyGrid | null) =>
      !!other &&
      other.width === grid.width &&
      other.height === grid.height &&
      Math.abs(other.resolution - grid.resolution) < 1e-4 &&
      Math.abs(other.origin.x - grid.origin.x) < 1e-3 &&
      Math.abs(other.origin.y - grid.origin.y) < 1e-3;
    const blend = (base: [number, number, number], r: number, g: number, b: number, a: number): [number, number, number] => [
      Math.round(base[0] * (1 - a) + r * a),
      Math.round(base[1] * (1 - a) + g * a),
      Math.round(base[2] * (1 - a) + b * a),
    ];
    const costCells = showCostmap && sameGrid(costmap) ? costmap!.cells : null;
    const keepoutCells = showKeepout && sameGrid(keepoutMap) ? keepoutMap!.cells : null;
    grid.cells.forEach((cell, index) => {
      const x = index % grid.width, y = grid.height - 1 - Math.floor(index / grid.width);
      const offset = (y * grid.width + x) * 4;
      const gray = cell < 0 ? 145 : Math.round(255 * (1 - cell / 100));
      let rgb: [number, number, number] = [gray, gray, gray];
      if (costCells) {
        const c = costCells[index];
        if (c >= 99) rgb = blend(rgb, 219, 39, 119, 0.55);
        else if (c > 0) rgb = blend(rgb, 59, 130, 246, Math.min(0.50, 0.14 + (c / 100) * 0.36));
      }
      if (keepoutCells && keepoutCells[index] >= 50) {
        rgb = blend(rgb, 239, 68, 68, 0.55);
      }
      image.data.set([rgb[0], rgb[1], rgb[2], 255], offset);
    });
    ctx.putImageData(image, 0, 0);
    // Fallback overlay drawing when costmap/keepout grid bounds differ from /map.
    const drawOverlayGrid = (overlay: OccupancyGrid | null | undefined, modeKind: "costmap" | "keepout") => {
      if (!overlay || sameGrid(overlay)) return;
      const stepPx = Math.max(1, overlay.resolution / grid.resolution);
      const oYaw = (overlay.origin.yaw * Math.PI) / 180;
      const cosO = Math.cos(oYaw), sinO = Math.sin(oYaw);
      for (let idx = 0; idx < overlay.cells.length; idx++) {
        const c = overlay.cells[idx];
        if (modeKind === "keepout" ? c < 50 : c <= 0) continue;
        const gx = (idx % overlay.width + 0.5) * overlay.resolution;
        const gy = (Math.floor(idx / overlay.width) + 0.5) * overlay.resolution;
        const wx = overlay.origin.x + cosO * gx - sinO * gy;
        const wy = overlay.origin.y + sinO * gx + cosO * gy;
        const pt = toCanvasPoint({ x: wx, y: wy });
        ctx.fillStyle =
          modeKind === "keepout"
            ? "rgba(239, 68, 68, 0.55)"
            : c >= 99
              ? "rgba(219, 39, 119, 0.55)"
              : `rgba(59, 130, 246, ${Math.min(0.50, 0.14 + (c / 100) * 0.36).toFixed(2)})`;
        ctx.fillRect(pt.x - stepPx / 2, pt.y - stepPx / 2, stepPx, stepPx);
      }
    };
    if (showCostmap) drawOverlayGrid(costmap, "costmap");
    if (showKeepout) drawOverlayGrid(keepoutMap, "keepout");
    if (path?.length) {
      ctx.strokeStyle = "#1769e0"; ctx.lineWidth = Math.max(1, .03/grid.resolution);
      ctx.setLineDash([3, 3]); ctx.beginPath();
      path.forEach((p,i)=>{
        const { x, y } = toCanvasPoint(p);
        if (i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
      }); ctx.stroke(); ctx.setLineDash([]);
    }
    const drawMarker = (target: RobotPose, color: string) => {
      const { x, y } = toCanvasPoint(target);
      const r = Math.max(5, 0.22 / grid.resolution);
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(-((target.yaw - grid.origin.yaw) * Math.PI) / 180);
      ctx.lineCap = "round";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = Math.max(3, 0.08 / grid.resolution);
      ctx.beginPath();
      ctx.arc(0, 0, r * 0.55, 0, Math.PI * 2);
      ctx.moveTo(0, 0);
      ctx.lineTo(r * 1.85, 0);
      ctx.stroke();
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = Math.max(1.8, 0.045 / grid.resolution);
      ctx.beginPath();
      ctx.arc(0, 0, r * 0.55, 0, Math.PI * 2);
      ctx.moveTo(0, 0);
      ctx.lineTo(r * 1.85, 0);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(r * 2.25, 0);
      ctx.lineTo(r * 1.4, r * 0.55);
      ctx.lineTo(r * 1.4, -r * 0.55);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    };
    if (pose && lidar?.ranges?.length) {
      const robotYaw = (pose.yaw * Math.PI) / 180;
      const cosR = Math.cos(robotYaw), sinR = Math.sin(robotYaw);
      const isFlippedLaser = !lidar.frame || lidar.frame === "laser_frame";
      const lxOff = isFlippedLaser ? 0.06 : 0.0;
      const laserSign = isFlippedLaser ? -1 : 1;
      const a0 = lidar.angleMin ?? 0;
      const da = lidar.angleIncrement ?? (Math.PI * 2) / lidar.ranges.length;
      const dot = Math.max(1.4, 0.04 / grid.resolution);
      ctx.fillStyle = "#ef4444";
      for (let i = 0; i < lidar.ranges.length; i++) {
        const r = lidar.ranges[i];
        if (r === null || !Number.isFinite(r) || r <= 0) continue;
        const ang = a0 + i * da;
        const bx = lxOff + laserSign * r * Math.cos(ang);
        const by = laserSign * r * Math.sin(ang);
        const mx = pose.x + cosR * bx - sinR * by;
        const my = pose.y + sinR * bx + cosR * by;
        const pt = toCanvasPoint({ x: mx, y: my });
        if (pt.x >= 0 && pt.x <= grid.width && pt.y >= 0 && pt.y <= grid.height) {
          ctx.fillRect(pt.x - dot / 2, pt.y - dot / 2, dot, dot);
        }
      }
    }
    if (showAiHumans && socialTracks?.length) {
      const lineW = Math.max(1.5, 0.04 / grid.resolution);
      const humanR = Math.max(3.5, 0.14 / grid.resolution);
      const discR = Math.max(5.5, 0.28 / grid.resolution);
      const drawArrowHead = (x: number, y: number, angRad: number, color: string, len: number) => {
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(angRad);
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.moveTo(len, 0);
        ctx.lineTo(-len * 0.7, len * 0.55);
        ctx.lineTo(-len * 0.7, -len * 0.55);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      };
      for (const tr of socialTracks) {
        if (tr.history.length >= 2) {
          ctx.strokeStyle = "#94a3b8";
          ctx.lineWidth = Math.max(1.2, lineW * 0.8);
          ctx.beginPath();
          tr.history.forEach(([hx, hy], idx) => {
            const p = toCanvasPoint({ x: hx, y: hy });
            if (idx === 0) ctx.moveTo(p.x, p.y);
            else ctx.lineTo(p.x, p.y);
          });
          ctx.stroke();
        }
        if (!tr.held && tr.predicted.length >= 2) {
          const pts = tr.predicted.map(([px, py]) => toCanvasPoint({ x: px, y: py }));
          const endPt = pts[pts.length - 1];
          ctx.fillStyle = "rgba(249, 115, 22, 0.18)";
          ctx.beginPath();
          ctx.arc(endPt.x, endPt.y, discR, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = "#f97316";
          ctx.lineWidth = lineW * 1.15;
          ctx.beginPath();
          pts.forEach((p, idx) => {
            if (idx === 0) ctx.moveTo(p.x, p.y);
            else ctx.lineTo(p.x, p.y);
          });
          ctx.stroke();
          const prevPt = pts[pts.length - 2];
          const ang = Math.atan2(endPt.y - prevPt.y, endPt.x - prevPt.x);
          if (Math.hypot(endPt.x - prevPt.x, endPt.y - prevPt.y) > 0.5) {
            drawArrowHead(endPt.x, endPt.y, ang, "#ea580c", Math.max(4, humanR * 1.1));
          }
        }
        const cur = toCanvasPoint({ x: tr.position[0], y: tr.position[1] });
        const fill = tr.warming ? "#f59e0b" : "#10b981";
        ctx.fillStyle = tr.warming ? "rgba(245, 158, 11, 0.22)" : "rgba(16, 185, 129, 0.22)";
        ctx.beginPath();
        ctx.arc(cur.x, cur.y, discR * 0.85, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = fill;
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = Math.max(1.2, 0.03 / grid.resolution);
        ctx.beginPath();
        ctx.arc(cur.x, cur.y, humanR, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        if (tr.heading !== null && Number.isFinite(tr.heading)) {
          const dirRad = -((tr.heading - grid.origin.yaw) * Math.PI) / 180;
          const tipX = cur.x + Math.cos(dirRad) * humanR * 2.1;
          const tipY = cur.y + Math.sin(dirRad) * humanR * 2.1;
          ctx.strokeStyle = "#047857";
          ctx.lineWidth = Math.max(1.4, lineW * 0.9);
          ctx.beginPath();
          ctx.moveTo(cur.x, cur.y);
          ctx.lineTo(tipX, tipY);
          ctx.stroke();
          drawArrowHead(tipX, tipY, dirRad, "#047857", Math.max(3.2, humanR * 0.85));
        }
        ctx.font = `bold ${Math.max(8, Math.round(humanR * 2.1))}px sans-serif`;
        ctx.fillStyle = "#0f172a";
        ctx.fillText(`#${tr.id}`, cur.x + humanR + 2, cur.y - humanR);
      }
    }
    if (goal) drawMarker(goal, "#9333ea");
    if (initialPose) drawMarker(initialPose, "#ea580c");
    if (dragYaw) drawMarker(dragYaw, "#16a34a");
    if (!pose) return;
    const { x, y } = toCanvasPoint(pose);
    ctx.save();
    ctx.translate(x, y); ctx.rotate(-(pose.yaw-grid.origin.yaw)*Math.PI/180);
    const size = Math.max(3, .12/grid.resolution);
    ctx.fillStyle = "#1769e0";
    ctx.beginPath(); ctx.moveTo(size*2, 0); ctx.lineTo(-size, size); ctx.lineTo(-size, -size); ctx.closePath(); ctx.fill();
    ctx.restore();
  }, [grid, keepoutMap, costmap, socialTracks, showKeepout, showCostmap, showAiHumans, pose, lidar, path, goal, initialPose, dragYaw]);
  const handlePointerDown = (event: PointerEvent<HTMLCanvasElement>) => {
    if (!onSelectPose || event.button !== 0) return;
    const world = clientToWorld(event.clientX, event.clientY, false);
    if (!world) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragStart.current = { clientX: event.clientX, clientY: event.clientY, x: world.x, y: world.y };
    setDragYaw(null);
  };
  const handlePointerMove = (event: PointerEvent<HTMLCanvasElement>) => {
    const start = dragStart.current;
    if (!start) return;
    if (Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) < 8) {
      setDragYaw(null);
      return;
    }
    const world = clientToWorld(event.clientX, event.clientY, true);
    if (!world) return;
    const yaw = Number(((Math.atan2(world.y - start.y, world.x - start.x) * 180) / Math.PI).toFixed(0));
    setDragYaw({ x: start.x, y: start.y, yaw });
  };
  const handlePointerUp = (event: PointerEvent<HTMLCanvasElement>) => {
    const start = dragStart.current;
    if (!start) return;
    dragStart.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    const world = clientToWorld(event.clientX, event.clientY, true);
    const moved = Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) >= 8;
    const yaw = moved && world
      ? Number(((Math.atan2(world.y - start.y, world.x - start.x) * 180) / Math.PI).toFixed(0))
      : undefined;
    setDragYaw(null);
    onSelectPose?.({ x: start.x, y: start.y, yaw });
  };
  return <div className={`map-viewer ${compact ? "compact" : ""}`}>
    <canvas ref={canvas} width={grid.width} height={grid.height}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={() => { dragStart.current = null; setDragYaw(null); }}
      style={{ width: "100%", height: "100%", objectFit: "contain", imageRendering: "pixelated", touchAction: "none", cursor: onSelectPose ? "crosshair" : undefined }}
      role="img" aria-label="Measured ROS occupancy grid; robot pose shown only when map TF is fresh" />
    <div className="map-demo"><Badge>ROS map · {pose ? "TF pose" : "pose unavailable"}</Badge></div>
  </div>;
}
