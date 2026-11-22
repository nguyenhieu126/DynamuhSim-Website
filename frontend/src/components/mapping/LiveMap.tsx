import { useEffect, useRef } from "react";
import type { OccupancyGrid, RobotPose } from "../../types/robot";
import { Badge } from "../common/UI";

export function LiveMap({ grid, pose, path, compact }: { grid: OccupancyGrid; pose: RobotPose | null; path?: RobotPose[]; compact: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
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
      const rotation = grid.origin.yaw*Math.PI/180;
      ctx.strokeStyle = "#1769e0"; ctx.lineWidth = Math.max(1, .03/grid.resolution);
      ctx.setLineDash([3, 3]); ctx.beginPath();
      path.forEach((p,i)=>{
        const dx=p.x-grid.origin.x, dy=p.y-grid.origin.y;
        const x=(Math.cos(rotation)*dx+Math.sin(rotation)*dy)/grid.resolution;
        const y=grid.height-(-Math.sin(rotation)*dx+Math.cos(rotation)*dy)/grid.resolution;
        if (i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
      }); ctx.stroke(); ctx.setLineDash([]);
    }
    if (!pose) return;
    const yaw = grid.origin.yaw * Math.PI / 180;
    const dx = pose.x - grid.origin.x, dy = pose.y - grid.origin.y;
    const x = (Math.cos(yaw)*dx + Math.sin(yaw)*dy) / grid.resolution;
    const y = grid.height - (-Math.sin(yaw)*dx + Math.cos(yaw)*dy) / grid.resolution;
    ctx.save();
    ctx.translate(x, y); ctx.rotate(-(pose.yaw-grid.origin.yaw)*Math.PI/180);
    const size = Math.max(3, .12/grid.resolution);
    ctx.fillStyle = "#1769e0";
    ctx.beginPath(); ctx.moveTo(size*2, 0); ctx.lineTo(-size, size); ctx.lineTo(-size, -size); ctx.closePath(); ctx.fill();
    ctx.restore();
  }, [grid, pose, path]);
  return <div className={`map-viewer ${compact ? "compact" : ""}`}>
    <canvas ref={canvas} width={grid.width} height={grid.height}
      style={{ width: "100%", height: "100%", objectFit: "contain", imageRendering: "pixelated" }}
      role="img" aria-label="Measured ROS occupancy grid; robot pose shown only when map TF is fresh" />
    <div className="map-demo"><Badge>ROS map · {pose ? "TF pose" : "pose unavailable"}</Badge></div>
  </div>;
}
