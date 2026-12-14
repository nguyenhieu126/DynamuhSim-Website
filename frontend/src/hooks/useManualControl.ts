import { useCallback, useEffect, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
export const directions = {
  w: [1, 0, 0],
  s: [-1, 0, 0],
  a: [0, 1, 0],
  d: [0, -1, 0],
  q: [0, 0, 1],
  e: [0, 0, -1],
} as const;
export type Direction = keyof typeof directions;
export function useManualControl(speed: number) {
  const { mode, owner, move, halt, authenticated, snapshot, canOperate, selectedDriveMode } = useRobot();
  const [active, setActive] = useState<Direction | null>(null);
  const held = useRef<Direction | null>(null);
  const moveRef = useRef(move);
  moveRef.current = move;
  const enabled = canOperate && selectedDriveMode === "manual" && owner === "manual" && (mode === "demo" ||
    (authenticated && snapshot?.status.controlVerified === true && snapshot.status.ownership === "manual"));
  const release = useCallback(() => {
    if (held.current === null) return;
    held.current = null;
    setActive(null);
    halt();
  }, [halt]);
  const press = useCallback(
    (key: Direction) => {
      if (!enabled) return;
      held.current = key;
      setActive(key);
    },
    [enabled],
  );
  const pressRef = useRef(press);
  pressRef.current = press;
  useEffect(() => {
    const editable = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      (["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) ||
        target.isContentEditable);
    const down = (event: KeyboardEvent) => {
      if (
        editable(event.target) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.repeat
      )
        return;
      const key = event.key.toLowerCase();
      if (key in directions) {
        event.preventDefault();
        pressRef.current(key as Direction);
      }
    };
    const up = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === held.current) release();
    };
    const hidden = () => {
      if (document.hidden) release();
    };
    const pointerReleased = () => {
      if (held.current !== null) release();
    };
    document.addEventListener("keydown", down);
    document.addEventListener("keyup", up);
    window.addEventListener("blur", release);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pointerup", pointerReleased);
    window.addEventListener("pointercancel", pointerReleased);
    return () => {
      document.removeEventListener("keydown", down);
      document.removeEventListener("keyup", up);
      window.removeEventListener("blur", release);
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pointerup", pointerReleased);
      window.removeEventListener("pointercancel", pointerReleased);
      release();
    };
  }, [release]);
  useEffect(() => {
    if (!enabled) release();
  }, [enabled, release]);
  const liveVx = Math.min(snapshot?.control?.limits?.[0] ?? 0, 0.20);
  const liveVy = Math.min(snapshot?.control?.limits?.[1] ?? 0, 0.15);
  const liveWz = Math.min(snapshot?.control?.limits?.[2] ?? 0, 0.80);
  useEffect(() => {
    const tick = () => {
      const key = held.current;
      if (key && enabled) {
        const [x, y, z] = directions[key];
        moveRef.current({
          vx: (x * (mode === "demo" ? 0.8 : liveVx) * speed) / 100,
          vy: (y * (mode === "demo" ? 0.8 : liveVy) * speed) / 100,
          wz: (z * (mode === "demo" ? 1 : liveWz) * speed) / 100,
        });
      }
    };
    const timer = window.setInterval(tick, 100);
    return () => window.clearInterval(timer);
  }, [speed, mode, liveVx, liveVy, liveWz, enabled]);
  return {
    active,
    press,
    release,
    enabled,
  };
}
