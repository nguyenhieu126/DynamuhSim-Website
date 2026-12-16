import { useEffect, useRef, type MouseEvent } from "react";
import type { OccupancyGrid, RobotPose } from "../../types/robot";
import { Badge } from "../common/UI";

export function LiveMap({
  grid,
  pose,
  path,
  goal,
  initialPose,
  onSelectPoint,
  compact,
}: {
  grid: OccupancyGrid;
  pose: RobotPose | null;
  path?: RobotPose[];
  goal?: RobotPose | null;
  initialPose?: RobotPose | null;
  onSelectPoint?: (point: { x: number; y: number }) => void;
  compact: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const toCanvasPoint = (pt: { x: number; y: number }) => {
    const yaw = (grid.origin.yaw * Math.PI) / 180;
    const dx = pt.x - grid.origin.x, dy = pt.y - grid.origin.y;
    return {
      x: (Math.cos(yaw) * dx + Math.sin(yaw) * dy) / grid.resolution,
      y: grid.height - (-Math.sin(yaw) * dx + Math.cos(yaw) * dy) / grid.resolution,
    };
  };
  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (!ctx) return;
    const image = ctx.createImageData(grid.width, grid.height);
    grid.cells.forEach((cell, index) => {
      const x = index % grid.width, y = grid.height - 1 - Math.floor(index / grid.width);
      const offset = (y * grid.width + x) * 4;
      const gray = cell < 0 ? 145 : Math.round(255 * (1 - cell / 100));
      image.data.set([gray, gray, gray, 255], offset);
    });
    ctx.putImageData(image, 0, 0);
    if (path?.length) {
      ctx.strokeStyle = "#1769e0"; ctx.lineWidth = Math.max(1, .03/grid.resolution);
      ctx.setLineDash([3, 3]); ctx.beginPath();
      path.forEach((p,i)=>{
        const { x, y } = toCanvasPoint(p);
        if (i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
      }); ctx.stroke(); ctx.setLineDash([]);
    }
    if (goal) {
      const { x, y } = toCanvasPoint(goal);
      const radius = Math.max(3, 0.14 / grid.resolution);
      ctx.save();
      ctx.strokeStyle = "#9333ea";
      ctx.lineWidth = Math.max(1.5, 0.03 / grid.resolution);
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.moveTo(x - radius * 1.4, y);
      ctx.lineTo(x + radius * 1.4, y);
      ctx.moveTo(x, y - radius * 1.4);
      ctx.lineTo(x, y + radius * 1.4);
      ctx.stroke();
      ctx.restore();
    }
    if (initialPose) {
      const { x, y } = toCanvasPoint(initialPose);
      const radius = Math.max(3, 0.14 / grid.resolution);
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(-((initialPose.yaw - grid.origin.yaw) * Math.PI) / 180);
      ctx.strokeStyle = "#ea580c";
      ctx.lineWidth = Math.max(1.5, 0.03 / grid.resolution);
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, Math.PI * 2);
      ctx.moveTo(0, 0);
      ctx.lineTo(radius * 1.8, 0);
      ctx.stroke();
      ctx.restore();
    }
    if (!pose) return;
    const { x, y } = toCanvasPoint(pose);
    ctx.save();
    ctx.translate(x, y); ctx.rotate(-(pose.yaw-grid.origin.yaw)*Math.PI/180);
    const size = Math.max(3, .12/grid.resolution);
    ctx.fillStyle = "#1769e0";
    ctx.beginPath(); ctx.moveTo(size*2, 0); ctx.lineTo(-size, size); ctx.lineTo(-size, -size); ctx.closePath(); ctx.fill();
    ctx.restore();
  }, [grid, pose, path, goal, initialPose]);
  const handleClick = (event: MouseEvent<HTMLCanvasElement>) => {
    if (!onSelectPoint || !canvas.current || grid.width <= 0 || grid.height <= 0) return;
    const rect = canvas.current.getBoundingClientRect();
    const scale = Math.min(rect.width / grid.width, rect.height / grid.height);
    if (!Number.isFinite(scale) || scale <= 0) return;
    const offsetX = (rect.width - grid.width * scale) / 2;
    const offsetY = (rect.height - grid.height * scale) / 2;
    const px = (event.clientX - rect.left - offsetX) / scale;
    const py = (event.clientY - rect.top - offsetY) / scale;
    if (px < 0 || px > grid.width || py < 0 || py > grid.height) return;
    const u = px * grid.resolution;
    const v = (grid.height - py) * grid.resolution;
    const yaw = (grid.origin.yaw * Math.PI) / 180;
    const worldX = grid.origin.x + Math.cos(yaw) * u - Math.sin(yaw) * v;
    const worldY = grid.origin.y + Math.sin(yaw) * u + Math.cos(yaw) * v;
    onSelectPoint({ x: Number(worldX.toFixed(2)), y: Number(worldY.toFixed(2)) });
  };
  return <div className={`map-viewer ${compact ? "compact" : ""}`}>
    <canvas ref={canvas} width={grid.width} height={grid.height}
      onClick={handleClick}
      style={{ width: "100%", height: "100%", objectFit: "contain", imageRendering: "pixelated", cursor: onSelectPoint ? "crosshair" : undefined }}
      role="img" aria-label="Measured ROS occupancy grid; robot pose shown only when map TF is fresh" />
    <div className="map-demo"><Badge>ROS map · {pose ? "TF pose" : "pose unavailable"}</Badge></div>
  </div>;
}
