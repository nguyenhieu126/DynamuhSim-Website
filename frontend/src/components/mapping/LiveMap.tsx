import { Hand, LocateFixed, Maximize2, Minimize2, Minus, Plus } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import type { FusedObject, LidarScan, OccupancyGrid, RobotPose, SocialTrack } from "../../types/robot";
import { Badge, Button } from "../common/UI";

/** Named point drawn over the map; `order` numbers the stops of a route. */
export type MapMark = { x: number; y: number; name: string; order?: string };

export function LiveMap({
  grid,
  keepoutMap,
  costmap,
  socialTracks,
  fusedObjects,
  showKeepout = false,
  showCostmap = false,
  showAiHumans = true,
  showFusedObjects = true,
  pose,
  lidar,
  path,
  goal,
  initialPose,
  onSelectPose,
  marks,
  compact,
}: {
  grid: OccupancyGrid;
  keepoutMap?: OccupancyGrid | null;
  costmap?: OccupancyGrid | null;
  socialTracks?: SocialTrack[];
  fusedObjects?: FusedObject[];
  showKeepout?: boolean;
  showCostmap?: boolean;
  showAiHumans?: boolean;
  showFusedObjects?: boolean;
  pose: RobotPose | null;
  lidar?: LidarScan | null;
  path?: RobotPose[];
  goal?: RobotPose | null;
  initialPose?: RobotPose | null;
  onSelectPose?: (selected: { x: number; y: number; yaw?: number }) => void;
  marks?: MapMark[];
  compact: boolean;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const dragStart = useRef<{ clientX: number; clientY: number; x: number; y: number } | null>(null);
  const panStart = useRef<{ clientX: number; clientY: number; panX: number; panY: number } | null>(null);
  const [dragYaw, setDragYaw] = useState<{ x: number; y: number; yaw: number } | null>(null);
  const [view, setView] = useState<{ zoom: number; x: number; y: number }>({ zoom: 1, x: 0, y: 0 });
  const [panMode, setPanMode] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const [size, setSize] = useState({ width: 0, height: 0 });
  const hasMarks = marks !== undefined;
  useEffect(() => {
    const el = containerRef.current;
    if (!el || !hasMarks) return;
    const observer = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasMarks]);

  const resetView = useCallback(() => {
    setView({ zoom: 1, x: 0, y: 0 });
  }, []);

  const zoomAt = useCallback((factor: number, cx?: number, cy?: number) => {
    const el = containerRef.current;
    const rect = el?.getBoundingClientRect();
    const mx = cx ?? (rect ? rect.width / 2 : 0);
    const my = cy ?? (rect ? rect.height / 2 : 0);
    setView((prev) => {
      const nextZoom = Math.max(1, Math.min(8, Number((prev.zoom * factor).toFixed(2))));
      if (nextZoom <= 1.01) return { zoom: 1, x: 0, y: 0 };
      const ratio = nextZoom / prev.zoom;
      return {
        zoom: nextZoom,
        x: mx - (mx - prev.x) * ratio,
        y: my - (my - prev.y) * ratio,
      };
    });
  }, []);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || compact) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      zoomAt(e.deltaY < 0 ? 1.22 : 1 / 1.22, mx, my);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [compact, zoomAt]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);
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
    const costmapColor = (c: number, isUnknownMap: boolean): [number, number, number, number] | null => {
      if (c <= 0) return null;
      // Match RViz official "costmap" color scheme:
      // 1..98: blue -> violet -> red inflation gradient; 99: cyan (inscribed); 100: magenta (lethal).
      if (isUnknownMap) {
        return c >= 100 ? [255, 0, 255, 0.22] : null;
      }
      if (c >= 100) return [255, 0, 255, 0.55];
      if (c === 99) return [0, 225, 255, 0.45];
      const v = Math.round((255 * c) / 100);
      return [v, 0, 255 - v, 0.36];
    };
    grid.cells.forEach((cell, index) => {
      const x = index % grid.width, y = grid.height - 1 - Math.floor(index / grid.width);
      const offset = (y * grid.width + x) * 4;
      const gray = cell < 0 ? 145 : Math.round(255 * (1 - cell / 100));
      let rgb: [number, number, number] = [gray, gray, gray];
      if (costCells) {
        const cm = costmapColor(costCells[index], cell < 0);
        if (cm) rgb = blend(rgb, cm[0], cm[1], cm[2], cm[3]);
      }
      if (keepoutCells && keepoutCells[index] >= 50) {
        const hatch = (x + y) % 6 < 2 ? 0.62 : 0.30;
        rgb = blend(rgb, 239, 68, 68, hatch);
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
        if (modeKind === "keepout") {
          ctx.fillStyle = "rgba(239, 68, 68, 0.45)";
        } else {
          const cm = costmapColor(c, false);
          if (!cm) continue;
          ctx.fillStyle = `rgba(${cm[0]}, ${cm[1]}, ${cm[2]}, ${cm[3]})`;
        }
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
    if (showFusedObjects && fusedObjects?.length) {
      const lineW = Math.max(1.4, 0.04 / grid.resolution);
      const drawArrow = (x: number, y: number, angRad: number, color: string, len: number) => {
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
      for (const obj of fusedObjects) {
        const cur = toCanvasPoint({ x: obj.position[0], y: obj.position[1] });
        const radPx = Math.max(4.0, (obj.radius || 0.22) / grid.resolution);
        const isPerson = obj.label === "person";
        const isDyn = obj.motion === "dynamic";
        const isStatic = obj.motion === "static";
        const stroke = isPerson ? "#0d9488" : isDyn ? "#e11d48" : isStatic ? "#0284c7" : "#ca8a04";
        const fill = isPerson
          ? "rgba(13, 148, 136, 0.22)"
          : isDyn
            ? "rgba(225, 29, 72, 0.28)"
            : isStatic
              ? "rgba(2, 132, 199, 0.24)"
              : "rgba(202, 138, 4, 0.22)";
        ctx.save();
        ctx.fillStyle = fill;
        ctx.strokeStyle = stroke;
        ctx.lineWidth = Math.max(1.5, lineW);
        if (isStatic && !isPerson) ctx.setLineDash([3, 2]);
        ctx.beginPath();
        ctx.arc(cur.x, cur.y, radPx, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.restore();
        if (isDyn && obj.heading !== null && Number.isFinite(obj.heading) && obj.speed >= 0.08) {
          const dirRad = -((obj.heading - grid.origin.yaw) * Math.PI) / 180;
          const vecLen = Math.max(radPx * 1.5, Math.min(radPx * 3.5, (obj.speed * 0.8) / grid.resolution));
          const tipX = cur.x + Math.cos(dirRad) * vecLen;
          const tipY = cur.y + Math.sin(dirRad) * vecLen;
          ctx.strokeStyle = stroke;
          ctx.lineWidth = Math.max(1.6, lineW * 1.1);
          ctx.beginPath();
          ctx.moveTo(cur.x, cur.y);
          ctx.lineTo(tipX, tipY);
          ctx.stroke();
          drawArrow(tipX, tipY, dirRad, stroke, Math.max(4, radPx * 0.65));
        }
        const kind = isPerson ? "P" : isDyn ? "D" : isStatic ? "S" : "?";
        const src = obj.sources ? ` ${obj.sources}` : "";
        const tag = `#${obj.id} ${kind}${src}`;
        const fs = Math.max(7, Math.round(Math.min(11, radPx * 1.1)));
        ctx.font = `bold ${fs}px sans-serif`;
        const tw = ctx.measureText(tag).width;
        const tx = cur.x - tw / 2;
        const ty = cur.y + radPx + fs + 1;
        ctx.fillStyle = "rgba(15, 23, 42, 0.72)";
        ctx.fillRect(tx - 2, ty - fs + 1, tw + 4, fs + 2);
        ctx.fillStyle = "#f8fafc";
        ctx.fillText(tag, tx, ty);
      }
    }
    if (showAiHumans && socialTracks?.length) {
      const lineW = Math.max(1.8, 0.05 / grid.resolution);
      const humanR = Math.max(4.5, 0.16 / grid.resolution);
      const discR = Math.max(7.0, 0.28 / grid.resolution);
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
          ctx.strokeStyle = "#475569";
          ctx.lineWidth = Math.max(1.5, lineW * 0.85);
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
          const midPt = pts[Math.floor(pts.length / 2)];
          const endPt = pts[pts.length - 1];
          // Intermediate + final predicted occupancy discs (matches RViz mask_6 / mask_12)
          for (const discPt of [midPt, endPt]) {
            ctx.fillStyle = "rgba(249, 115, 22, 0.20)";
            ctx.strokeStyle = "rgba(234, 88, 12, 0.45)";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.arc(discPt.x, discPt.y, discR, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          }
          ctx.strokeStyle = "#f97316";
          ctx.lineWidth = lineW * 1.25;
          ctx.beginPath();
          pts.forEach((p, idx) => {
            if (idx === 0) ctx.moveTo(p.x, p.y);
            else ctx.lineTo(p.x, p.y);
          });
          ctx.stroke();
          // Future sample dots along trajectory
          ctx.fillStyle = "#ea580c";
          for (let i = 1; i < pts.length; i += 2) {
            ctx.beginPath();
            ctx.arc(pts[i].x, pts[i].y, Math.max(1.4, lineW * 0.55), 0, Math.PI * 2);
            ctx.fill();
          }
          const prevPt = pts[pts.length - 2];
          const ang = Math.atan2(endPt.y - prevPt.y, endPt.x - prevPt.x);
          if (Math.hypot(endPt.x - prevPt.x, endPt.y - prevPt.y) > 0.5) {
            drawArrowHead(endPt.x, endPt.y, ang, "#ea580c", Math.max(5, humanR * 1.15));
          }
        }
        const cur = toCanvasPoint({ x: tr.position[0], y: tr.position[1] });
        const fill = tr.warming ? "#f59e0b" : "#10b981";
        ctx.fillStyle = tr.warming ? "rgba(245, 158, 11, 0.28)" : "rgba(16, 185, 129, 0.28)";
        ctx.strokeStyle = tr.warming ? "rgba(217, 119, 6, 0.7)" : "rgba(5, 150, 105, 0.7)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(cur.x, cur.y, discR, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = fill;
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = Math.max(1.5, 0.04 / grid.resolution);
        ctx.beginPath();
        ctx.arc(cur.x, cur.y, humanR, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        if (tr.heading !== null && Number.isFinite(tr.heading)) {
          const dirRad = -((tr.heading - grid.origin.yaw) * Math.PI) / 180;
          const tipX = cur.x + Math.cos(dirRad) * humanR * 2.4;
          const tipY = cur.y + Math.sin(dirRad) * humanR * 2.4;
          ctx.strokeStyle = "#065f46";
          ctx.lineWidth = Math.max(1.8, lineW);
          ctx.beginPath();
          ctx.moveTo(cur.x, cur.y);
          ctx.lineTo(tipX, tipY);
          ctx.stroke();
          drawArrowHead(tipX, tipY, dirRad, "#065f46", Math.max(4, humanR * 0.95));
        }
        const tag = `#${tr.id}${tr.warming ? " ĐANG NHẬN" : tr.held ? " ĐỨNG YÊN" : " AI"}`;
        const fontSize = Math.max(8, Math.round(humanR * 1.7));
        ctx.font = `bold ${fontSize}px sans-serif`;
        const tw = ctx.measureText(tag).width;
        const tx = cur.x + humanR + 2;
        const ty = cur.y - humanR - 1;
        ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
        ctx.fillRect(tx - 2, ty - fontSize + 1, tw + 4, fontSize + 3);
        ctx.fillStyle = "#ffffff";
        ctx.fillText(tag, tx, ty);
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
  }, [grid, keepoutMap, costmap, socialTracks, fusedObjects, showKeepout, showCostmap, showAiHumans, showFusedObjects, pose, lidar, path, goal, initialPose, dragYaw]);
  const handlePointerDown = (event: PointerEvent<HTMLCanvasElement>) => {
    // Right-click, middle-click, or active Pan Mode drags the map view instead of placing a pose.
    const wantsPan = !compact && (event.button === 1 || event.button === 2 || (event.button === 0 && panMode));
    if (wantsPan) {
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      panStart.current = { clientX: event.clientX, clientY: event.clientY, panX: view.x, panY: view.y };
      return;
    }
    if (!onSelectPose || event.button !== 0) return;
    const world = clientToWorld(event.clientX, event.clientY, false);
    if (!world) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragStart.current = { clientX: event.clientX, clientY: event.clientY, x: world.x, y: world.y };
    setDragYaw(null);
  };
  const handlePointerMove = (event: PointerEvent<HTMLCanvasElement>) => {
    if (panStart.current) {
      const dx = event.clientX - panStart.current.clientX;
      const dy = event.clientY - panStart.current.clientY;
      const nextX = panStart.current.panX + dx;
      const nextY = panStart.current.panY + dy;
      setView((prev) => ({ ...prev, x: nextX, y: nextY }));
      return;
    }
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
    if (panStart.current) {
      panStart.current = null;
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
      return;
    }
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
  return (
    <div
      ref={containerRef}
      className={`map-viewer ${compact ? "compact" : ""} ${expanded ? "is-expanded" : ""}`}
      onContextMenu={(e) => { if (!compact) e.preventDefault(); }}
    >
      <div
        className="map-stage"
        style={{
          transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})`,
          transformOrigin: "0 0",
          width: "100%",
          height: "100%",
        }}
      >
        <canvas
          ref={canvas}
          width={grid.width}
          height={grid.height}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={() => { dragStart.current = null; panStart.current = null; setDragYaw(null); }}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "contain",
            imageRendering: "pixelated",
            touchAction: "none",
            cursor: panMode ? "grab" : onSelectPose ? "crosshair" : "default",
          }}
          role="img"
          aria-label="Bản đồ ROS và vị trí robot"
        />
        {!!marks?.length && size.width > 0 && (() => {
          // Drawn over the canvas at screen size: names stay sharp and readable at every zoom level.
          const px = 1 / (Math.min(size.width / grid.width, size.height / grid.height) * view.zoom);
          return (
            <svg className="map-marks" viewBox={`0 0 ${grid.width} ${grid.height}`} aria-hidden="true">
              {marks.map((mark, i) => {
                const { x, y } = toCanvasPoint(mark);
                const half = mark.order ? Math.max(10, mark.order.length * 3.5 + 5) : 5;
                return (
                  <g key={i} transform={`translate(${x} ${y}) scale(${px})`} className={mark.order ? "stop" : ""}>
                    {mark.order
                      ? <><rect x={-half} y={-10} width={2 * half} height={20} rx={10} /><text className="order" textAnchor="middle" y={4}>{mark.order}</text></>
                      : <circle r={5} />}
                    <text x={half + 4} y={4}>{mark.name}</text>
                  </g>
                );
              })}
            </svg>
          );
        })()}
      </div>
      {!compact && (
        <div className="map-tools">
          <Button
            className="icon-button"
            aria-label={expanded ? "Thu nhỏ bản đồ" : "Phóng to bản đồ"}
            title={expanded ? "Thu nhỏ bản đồ (Esc)" : "Phóng to bản đồ"}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
          </Button>
          <Button
            className="icon-button"
            aria-label="Phóng to"
            title="Phóng to (hoặc lăn chuột)"
            onClick={() => zoomAt(1.35)}
          >
            <Plus size={18} />
          </Button>
          <Button
            className="icon-button"
            aria-label="Thu nhỏ"
            title="Thu nhỏ (hoặc lăn chuột)"
            onClick={() => zoomAt(1 / 1.35)}
          >
            <Minus size={18} />
          </Button>
          <Button
            className="icon-button"
            aria-label="Về giữa bản đồ"
            title="Về giữa bản đồ"
            onClick={resetView}
          >
            <LocateFixed size={16} />
          </Button>
          <Button
            className={`icon-button ${panMode ? "active" : ""}`}
            aria-label="Kéo bản đồ"
            title={panMode ? "Đang bật kéo bản đồ" : "Bật kéo bản đồ (hoặc giữ chuột phải)"}
            onClick={() => setPanMode((v) => !v)}
          >
            <Hand size={16} />
          </Button>
        </div>
      )}
      <div className="map-demo">
        <Badge>
          Bản đồ ROS · {pose ? "có vị trí robot" : "chưa có vị trí robot"}
          {view.zoom > 1.01 ? ` · ${view.zoom.toFixed(1)}×` : ""}
          {!compact && panMode ? " · Đang kéo" : ""}
        </Badge>
      </div>
    </div>
  );
}
